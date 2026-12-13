from replay import *
if __name__=='__main__':
 for policy in ['actual24','bt24']:
  process('local-'+policy,private_cases(),['full','off','proof','proof18','proof380'],pace='bulk',policy=policy,seed=64616,build='bench9')
 process('bt24-words',pause_cases(),['full','off','proof','proof18'],pace='bulk',policy='bt24',seed=1704,build='bench9')
 if (D/'bin/bench9').is_file():subprocess.run([sys.executable,str(D/'code/packet_compare.py')],check=True)
