use std::io::{Read,Write};
use transcribe_cpp::{Model,ModelOptions,Backend,VadOptions,VadSession};
fn scores(session: &mut VadSession,x:&[f32],gain:f32)->(f32,f32,bool) {
    let y:Vec<_>=x.iter().map(|z| (z*gain).clamp(-1.,1.)).collect();
    let result=session.run(&y,&VadOptions {threshold:0.4, min_speech_ms:160,..VadOptions::default()}).unwrap();
    (result.probs.iter().copied().fold(0.,f32::max),
    result.probs.windows(2).map(|p|p[0].min(p[1])).fold(0.,f32::max), !result.segments.is_empty())
}
fn main(){
 let mut session= Model::load_with(std::env::var("HEX_VAD_MODEL").unwrap(),&ModelOptions{backend:Backend::Cpu,..Default::default()}).unwrap().vad_session().unwrap();
 let mut input=std::io::stdin().lock();
 let mut output=std::io::stdout().lock();
 loop {
  let mut header=[0u8;4];
  if input.read_exact(&mut header).is_err(){break;}
  let n=u32::from_le_bytes(header) as usize;
  assert!(n<=32000);
  let mut buf=vec![0u8;4*n];
  input.read_exact(&mut buf).unwrap();
  let x=buf.chunks_exact(4).map(|r|f32::from_le_bytes(r.try_into().unwrap())).collect::<Vec<f32>>();
  let peak=x.iter().map(|v|v.abs()).fold(0f32,f32::max);
  let rms=(x.iter().map(|v|v*v).sum::<f32>()/x.len() as f32).sqrt();
  let gain=(0.035/rms).min(0.85/peak).clamp(1.,32.);
  let mut ans=vec![];
  for g in [1.,gain,32.] {
   let (a,b,c)=scores(&mut session,&x,g);ans.push(a);ans.push(b);ans.push(if c{1.}else{0.});
  }
  for a in ans {output.write_all(&a.to_le_bytes()).unwrap();}
  output.flush().unwrap();
 }
}
