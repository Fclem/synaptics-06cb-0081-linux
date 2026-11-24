/* Linux/Ubuntu TOD-1 image driver for the Yoga 920 06cb:0081. */
#include <fpi-image-device.h>
#include <fpi-image.h>
#include <gmodule.h>
#include <signal.h>
#include <sys/prctl.h>
#include <unistd.h>

#ifndef CAPTURE_HELPER
#error "Define CAPTURE_HELPER as an absolute executable path"
#endif

enum { IMAGE_WIDTH = 112, IMAGE_HEIGHT = 112, FRAME_BYTES = IMAGE_WIDTH * IMAGE_HEIGHT };

typedef enum { EXPECT_READY, EXPECT_PRESS, EXPECT_PIXELS, EXPECT_LIFT } WirePhase;
typedef enum { RUNNING, FAIL_ACTIVATE, FAIL_SESSION, DEACTIVATE, CLOSE } StopReason;

typedef struct {
    FpImageDevice parent;
    GSubprocess *child;
    GCancellable *io_cancel;
    GCancellable *action_cancel;
    gulong cancel_handler;
    GSource *kill_timer;
    gboolean reaped, reading;
    WirePhase phase;
    FpiImageDeviceState state;
    StopReason stop;
    GError *failure;
    guint8 marker;
    FpImage *frame;
} YogaImageDevice;

typedef FpImageDeviceClass YogaImageDeviceClass;
static GType yoga_image_device_get_type(void);
G_DEFINE_TYPE(YogaImageDevice, yoga_image_device, FP_TYPE_IMAGE_DEVICE)

G_MODULE_EXPORT GType fpi_tod_shared_driver_get_type(void);
G_MODULE_EXPORT GType
fpi_tod_shared_driver_get_type(void)
{
    return yoga_image_device_get_type();
}

static const FpIdEntry supported[] = {
    { .vid = 0x06cb, .pid = 0x0081 },
    { .vid = 0, .pid = 0 }
};

/* No later activation may reuse the pipe, read buffer or USB device until
 * BOTH the final read has returned and GLib has reaped this exact child. */
static void
finish_stop(YogaImageDevice *self)
{
    if (self->stop == RUNNING || self->reading || !self->reaped)
        return;

    StopReason reason = self->stop;
    GError *error = g_steal_pointer(&self->failure);
    FpImageDevice *dev = FP_IMAGE_DEVICE(self);
    if (self->kill_timer) {
        g_source_destroy(self->kill_timer);
        g_clear_pointer(&self->kill_timer, g_source_unref);
    }
    if (self->cancel_handler) {
        g_cancellable_disconnect(self->action_cancel, self->cancel_handler);
        self->cancel_handler = 0;
    }
    g_clear_object(&self->action_cancel);
    g_clear_object(&self->io_cancel);
    g_clear_object(&self->frame);
    g_clear_object(&self->child);
    self->stop = RUNNING;

    switch (reason) {
    case FAIL_ACTIVATE: fpi_image_device_activate_complete(dev, error); break;
    case FAIL_SESSION:  fpi_image_device_session_error(dev, error); break;
    case DEACTIVATE:    fpi_image_device_deactivate_complete(dev, error); break;
    case CLOSE:         fpi_image_device_close_complete(dev, error); break;
    case RUNNING:       g_assert_not_reached();
    }
}

static gboolean
kill_unresponsive_child(gpointer child)
{
    g_subprocess_force_exit(G_SUBPROCESS(child));
    return G_SOURCE_REMOVE;
}

static void
stop_child(YogaImageDevice *self, StopReason reason)
{
    gboolean first = self->stop == RUNNING;
    self->stop = reason;
    if (first) {
        g_cancellable_cancel(self->io_cancel);
        if (!self->reaped) {
            g_subprocess_send_signal(self->child, SIGTERM);
            self->kill_timer = g_timeout_source_new(2000);
            g_source_set_callback(self->kill_timer, kill_unresponsive_child,
                                  g_object_ref(self->child), g_object_unref);
            g_source_attach(self->kill_timer, g_main_context_get_thread_default());
        }
    }
    finish_stop(self);
}

static void
fail_capture(YogaImageDevice *self, GError *error)
{
    self->failure = error;
    stop_child(self, self->phase == EXPECT_READY ? FAIL_ACTIVATE : FAIL_SESSION);
}

static void
child_exited(GObject *source, GAsyncResult *result, gpointer data)
{
    g_autoptr(FpImageDevice) dev = data;
    YogaImageDevice *self = (YogaImageDevice *)dev;
    g_autoptr(GError) error = NULL;
    GSubprocess *child = G_SUBPROCESS(source);
    gboolean waited = g_subprocess_wait_finish(child, result, &error);
    self->reaped = TRUE;
    if (self->stop == RUNNING) {
        if (!error)
            error = fpi_device_error_new_msg(FP_DEVICE_ERROR_PROTO,
                                             "Native capture helper exited unexpectedly");
        fail_capture(self, g_steal_pointer(&error));
    } else {
        /* SIGTERM and delayed SIGKILL are expected on our stop path; do not
         * turn an independent helper failure into a successful capture. */
        if (waited && g_subprocess_get_if_exited(child) &&
            g_subprocess_get_exit_status(child) != 0)
            error = fpi_device_error_new_msg(FP_DEVICE_ERROR_PROTO,
                                             "Native capture helper failed (exit %d)",
                                             g_subprocess_get_exit_status(child));
        else if (waited && g_subprocess_get_if_signaled(child) &&
                 g_subprocess_get_term_sig(child) != SIGTERM &&
                 g_subprocess_get_term_sig(child) != SIGKILL)
            error = fpi_device_error_new_msg(FP_DEVICE_ERROR_PROTO,
                                             "Native capture helper terminated unexpectedly");
        if (!self->failure)
            self->failure = g_steal_pointer(&error);
        finish_stop(self);
    }
}

static void
read_done(GObject *source, GAsyncResult *result, gpointer data)
{
    g_autoptr(FpImageDevice) dev = data;
    YogaImageDevice *self = (YogaImageDevice *)dev;
    g_autoptr(GError) error = NULL;
    gsize got = 0;
    gboolean ok = g_input_stream_read_all_finish(G_INPUT_STREAM(source), result, &got, &error);
    self->reading = FALSE;
    if (self->stop != RUNNING) {
        finish_stop(self);
        return;
    }
    if (!ok || g_cancellable_set_error_if_cancelled(self->io_cancel, &error)) {
        fail_capture(self, g_steal_pointer(&error));
        return;
    }
    if (got != (self->phase == EXPECT_PIXELS ? FRAME_BYTES : 1)) {
        fail_capture(self, fpi_device_error_new_msg(FP_DEVICE_ERROR_PROTO,
                                                    "Unexpected end of native capture stream"));
        return;
    }

    /* Set the next phase before notifying libfprint: its state change (or
     * deactivation) can happen synchronously inside these calls. */
    switch (self->phase) {
    case EXPECT_READY:
        if (self->marker == 'R') {
            self->phase = EXPECT_PRESS;
            fpi_image_device_activate_complete(dev, NULL);
            return;
        }
        break;
    case EXPECT_PRESS:
        if (self->marker == 'F') {
            self->phase = EXPECT_PIXELS;
            fpi_image_device_report_finger_status(dev, TRUE);
            return;
        }
        break;
    case EXPECT_PIXELS:
        self->phase = EXPECT_LIFT;
        fpi_image_device_image_captured(dev, g_steal_pointer(&self->frame));
        return;
    case EXPECT_LIFT:
        if (self->marker == 'U') {
            self->phase = EXPECT_PRESS;
            fpi_image_device_report_finger_status(dev, FALSE);
            return;
        }
        break;
    }
    fail_capture(self, fpi_device_error_new_msg(FP_DEVICE_ERROR_PROTO,
                                                "Unexpected native capture marker"));
}

static void
read_next(YogaImageDevice *self)
{
    if (!self->child || self->stop != RUNNING || self->reading)
        return;

    gpointer buffer = &self->marker;
    gsize length = 1;
    switch (self->phase) {
    case EXPECT_READY: break;
    case EXPECT_PRESS:
        if (self->state != FPI_IMAGE_DEVICE_STATE_AWAIT_FINGER_ON)
            return;
        break;
    case EXPECT_PIXELS:
        if (self->state != FPI_IMAGE_DEVICE_STATE_CAPTURE)
            return;
        self->frame = fp_image_new(IMAGE_WIDTH, IMAGE_HEIGHT);
        self->frame->flags = FPI_IMAGE_PARTIAL;
        buffer = self->frame->data;
        length = FRAME_BYTES;
        break;
    case EXPECT_LIFT:
        if (self->state != FPI_IMAGE_DEVICE_STATE_AWAIT_FINGER_OFF)
            return;
        break;
    }
    self->reading = TRUE;
    g_input_stream_read_all_async(g_subprocess_get_stdout_pipe(self->child), buffer, length,
                                  G_PRIORITY_DEFAULT, self->io_cancel, read_done, g_object_ref(self));
}

static void
change_state(FpImageDevice *dev, FpiImageDeviceState state)
{
    YogaImageDevice *self = (YogaImageDevice *)dev;
    self->state = state;
    read_next(self);
}

static void
cancel_read(GCancellable *action, gpointer io_cancel)
{
    (void)action;
    /* Cancellation may originate on another thread. Only touch the
     * thread-safe token; all device and subprocess state is main-context owned. */
    g_cancellable_cancel(G_CANCELLABLE(io_cancel));
}

static void
bind_child_lifetime(gpointer expected_parent)
{
    /* A service exit must not leave a helper waiting for a finger. Check
     * getppid after prctl to close the race with exit between fork and prctl. */
    if (prctl(PR_SET_PDEATHSIG, SIGKILL, 0L, 0L, 0L) < 0 ||
        getppid() != GPOINTER_TO_INT(expected_parent))
        _exit(1);
}

static void
activate(FpImageDevice *dev)
{
    YogaImageDevice *self = (YogaImageDevice *)dev;
    GUsbDevice *usb = fpi_device_get_usb_device(FP_DEVICE(dev));
    gchar bus[4], address[4]; /* libgusb returns guint8 */
    g_autoptr(GError) error = NULL;
    if (!g_path_is_absolute(CAPTURE_HELPER)) {
        fpi_image_device_activate_complete(dev, fpi_device_error_new_msg(
            FP_DEVICE_ERROR_GENERAL, "Native capture helper path must be absolute"));
        return;
    }
    g_snprintf(bus, sizeof(bus), "%u", (guint)g_usb_device_get_bus(usb));
    g_snprintf(address, sizeof(address), "%u", (guint)g_usb_device_get_address(usb));
    g_autoptr(GSubprocessLauncher) launcher = g_subprocess_launcher_new(
        G_SUBPROCESS_FLAGS_STDOUT_PIPE | G_SUBPROCESS_FLAGS_STDERR_SILENCE);
    g_subprocess_launcher_set_child_setup(launcher, bind_child_lifetime,
                                          GINT_TO_POINTER(getpid()), NULL);
    self->child = g_subprocess_launcher_spawn(launcher, &error, CAPTURE_HELPER, bus, address, NULL);
    if (!self->child) {
        fpi_image_device_activate_complete(dev, g_steal_pointer(&error));
        return;
    }
    self->phase = EXPECT_READY;
    self->reaped = FALSE;
    self->io_cancel = g_cancellable_new();
    GCancellable *action = fpi_device_get_cancellable(FP_DEVICE(dev));
    if (action) {
        self->action_cancel = g_object_ref(action);
        self->cancel_handler = g_cancellable_connect(action, G_CALLBACK(cancel_read),
                                                     self->io_cancel, NULL);
    }
    /* Never cancel the wait itself: reaping is part of completing stop. */
    g_subprocess_wait_async(self->child, NULL, child_exited, g_object_ref(self));
    read_next(self);
}

static void
deactivate(FpImageDevice *dev)
{
    YogaImageDevice *self = (YogaImageDevice *)dev;
    if (self->child)
        stop_child(self, DEACTIVATE);
    else
        fpi_image_device_deactivate_complete(dev, NULL);
}

static void
open_device(FpImageDevice *dev)
{
    /* The USB parent is opened by libfprint. The native helper alone claims
     * its interface and checks ROM, provisioning and calibration before R. */
    fpi_image_device_open_complete(dev, NULL);
}

static void
close_device(FpImageDevice *dev)
{
    YogaImageDevice *self = (YogaImageDevice *)dev;
    if (self->child)
        stop_child(self, CLOSE);
    else
        fpi_image_device_close_complete(dev, NULL);
}

static void
yoga_image_device_init(YogaImageDevice *self)
{
    (void)self;
}

static void
yoga_image_device_class_init(YogaImageDeviceClass *klass)
{
    FpDeviceClass *device = FP_DEVICE_CLASS(klass);
    device->id = "synaptics_0081_native";
    device->full_name = "Synaptics 06cb:0081 (native image capture)";
    device->type = FP_DEVICE_TYPE_USB;
    device->id_table = supported;
    device->scan_type = FP_SCAN_TYPE_PRESS;

    /* Inherit FpImageDevice enrollment, NBIS matching, thresholds, features
     * and thermal limits. This is an image source, not match-on-chip storage. */
    klass->img_width = IMAGE_WIDTH;
    klass->img_height = IMAGE_HEIGHT;
    klass->img_open = open_device;
    klass->img_close = close_device;
    klass->activate = activate;
    klass->change_state = change_state;
    klass->deactivate = deactivate;
}
