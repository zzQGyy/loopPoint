import unittest,struct
from tools.image_build.repack_frozen import repack
class RepackTest(unittest.TestCase):
 def fixture(self):
  cp=b'old-cpio';cap=32;k=b'kernel-head'+cp+b'\0'*(cap-len(cp))+struct.pack('<Q',len(cp))+b'kernel-tail';fw=b'boot'+k+b'firmware-tail';return cp,cap,k,fw
 def test_noop_exact_and_replacement_bounded(self):
  cp,cap,k,fw=self.fixture();a,b,l=repack(k,cp,fw,cp,cap);self.assertEqual((a,b),(k,fw))
  new=b'new-cpio-longer';a,b,l=repack(k,cp,fw,new,cap);o=k.index(cp);self.assertEqual(a[o:o+len(new)],new);self.assertEqual(struct.unpack_from('<Q',a,o+cap)[0],len(new));self.assertEqual(b[:4],b'boot');self.assertEqual(b[-13:],b'firmware-tail')
 def test_oversize_rejected(self):
  cp,cap,k,fw=self.fixture()
  with self.assertRaises(ValueError):repack(k,cp,fw,b'x'*(cap+1),cap)
 def test_size_field_mismatch_rejected(self):
  cp,cap,k,fw=self.fixture();k=k.replace(struct.pack('<Q',len(cp)),struct.pack('<Q',999));fw=b'boot'+k
  with self.assertRaises(ValueError):repack(k,cp,fw,cp,cap)
 def test_wrong_firmware_rejected(self):
  cp,cap,k,fw=self.fixture()
  with self.assertRaises(ValueError):repack(k,cp,b'wrong',cp,cap)
if __name__=='__main__':unittest.main()
