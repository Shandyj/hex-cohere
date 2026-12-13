from scenarios import *
import struct
class Scorer:
 def __init__(self):
  self.p=subprocess.Popen([str(D/'bin/tailprob')],env=dict(os.environ,HEX_VAD_MODEL=str(VAD)),stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
 def run(self,x):
  self.p.stdin.write(struct.pack('<I',len(x))+x.astype('<f4').tobytes());self.p.stdin.flush()
  n=struct.unpack('<I',self.p.stdout.read(4))[0]
  return list(struct.unpack('<'+'f'*n,self.p.stdout.read(4*n)))
 def close(self):
  self.p.stdin.close();assert self.p.wait()==0
