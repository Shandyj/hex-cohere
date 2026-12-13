from scenarios import *
import struct
class Gate:
 def __init__(self):
  self.p=subprocess.Popen([str(D/'bin/gate')],env=dict(os.environ,HEX_VAD_MODEL=str(VAD)),stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
 def run(self,x):
  self.p.stdin.write(struct.pack('<I',len(x))+x.astype('<f4').tobytes());self.p.stdin.flush()
  return np.array(struct.unpack('<9f',self.p.stdout.read(36)))
 def close(self):
  self.p.stdin.close();assert self.p.wait()==0
