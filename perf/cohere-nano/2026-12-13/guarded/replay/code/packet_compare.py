from replay import *
for packet,jitter in [(32,False),(20,True),(21,True),(32,True),(20,False)]:
 if jitter:os.environ['HEX_REPLAY_OFFGRID']='1'
 else:os.environ.pop('HEX_REPLAY_OFFGRID',None)
 os.environ['HEX_REPLAY_PACKET_MS']=str(packet)
 label='local-aligned-'+str(packet)+('-offset' if jitter else '')
 process(label,private_cases(),['full','off','proof','proofPacket'],pace='bulk',policy='actual48',seed=31421,build='bench9')
