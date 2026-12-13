from scenarios import *
def run(build):
 for label,source in [('control','controlled'),('endings','natural'),('restarts','late'),('tones','tap'),('silent','noise')]:
  data = pause_cases() if source=='controlled' else cases(source)
  process('rate-'+label,data,['full','off','proof'],pace='bulk',policy='actual48',seed=491201,build=build)
if __name__=='__main__':
 run(sys.argv[1])
