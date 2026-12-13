use std::io::{Read,Write};
use transcribe_cpp::{Model,ModelOptions,Backend,VadOptions};
fn main(){
 let mut session=Model::load_with(std::env::var("HEX_VAD_MODEL").unwrap(), &ModelOptions{backend:Backend::Cpu,..Default::default()}).unwrap().vad_session().unwrap();
 let mut input=std::io::stdin().lock();
 let mut output=std::io::stdout().lock();
 loop {
  let mut header=[0u8;4];
  if input.read_exact(&mut header).is_err(){break;}
  let n=u32::from_le_bytes(header) as usize;
  assert!(n<=32000);
  let mut buf=vec![0u8;4*n];
  input.read_exact(&mut buf).unwrap();
  let mut x=buf.chunks_exact(4).map(|r|f32::from_le_bytes(r.try_into().unwrap())).collect::<Vec<f32>>();
  let peak=x.iter().map(|v|v.abs()).fold(0f32,f32::max);
  let rms=(x.iter().map(|v|v*v).sum::<f32>()/x.len() as f32).sqrt();
  let gain=(0.035/rms).min(0.85/peak).clamp(1.,32.);
  x.iter_mut().for_each(|v|*v*=gain);
  let mut p=session.run(&x,&VadOptions {threshold:0.4, min_speech_ms:32,..VadOptions::default()}).unwrap().probs;
  if peak<0.0003 {p.fill(0.);}
  output.write_all(&(p.len() as u32).to_le_bytes()).unwrap();
  for a in p {output.write_all(&a.to_le_bytes()).unwrap();}
  output.flush().unwrap();
 }
}
