"""Expected GET_FW_INFO(2) metadata, not a firmware image or attestation."""

# Derived from the six public module descriptors in the ASCII header of
# 6_07f_Lenovo.xpfwext (SHA-256 45f6e553ca59b0b3a17b4b93f6353ba43d71a7aa7d26205f732ca819365aa339).
# Wire format: LE16 success, major 1, minor 0, count 6; LE32 build time
# 0x58219550; then six <HHHHI> type/subtype/major/minor/size descriptors.
# This version pin is independent of authentication of the TLS session.
FWINFO_SHA256 = bytes.fromhex('ab4723a046e98330c06c76b6b1f47fecf970fec26054aa06dd447e32508e595a')
