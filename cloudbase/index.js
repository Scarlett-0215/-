const http = require('node:http');
const fs = require('node:fs');
const path = require('node:path');
const { loadPyodide } = require('pyodide');
const root = __dirname;
let busy = false;

async function main() {
  const py = await loadPyodide({indexURL: path.join(root,'node_modules','pyodide')+path.sep});
  py.FS.mkdir('/app');
  for(const file of ['engine.py','reference.py','report.py','dialogue.py','dispatch.py','test_report.json','acceptance_report.json']){
    py.FS.writeFile('/app/'+file, fs.readFileSync(path.join(root,file)));
  }
  py.runPython("import sys; sys.path.insert(0, '/app'); from dispatch import dispatch");
  const handler = py.globals.get('dispatch');
  http.createServer(async (req,res)=>{
    const send=(status,body,type='application/json; charset=utf-8')=>{
      res.writeHead(status,{'Content-Type':type,'Cache-Control':'no-store',
        'X-Content-Type-Options':'nosniff',
        'Content-Security-Policy':"default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"});
      res.end(body);
    };
    const route = req.url.split('?')[0];
    if(req.method==='GET' && route==='/'){
      send(200,fs.readFileSync(path.join(root,'web/index.html')),'text/html; charset=utf-8');return;
    }
    if(req.method==='GET' && route==='/favicon.ico'){send(204,'');return;}
    if(!['GET','POST'].includes(req.method)){send(405,JSON.stringify({message:'不支持此请求方法。'}));return;}
    if(req.method==='POST'){
      if(process.env.PUBLIC_ORIGIN && req.headers.origin && req.headers.origin!==process.env.PUBLIC_ORIGIN){
        send(400,JSON.stringify({message:'请求来源无效。'}));return;
      }
      if(!/^application\/json(?:;|$)/i.test(req.headers['content-type']||'')){
        send(400,JSON.stringify({message:'请使用 JSON 请求。'}));return;
      }
    }
    if(busy){send(429,JSON.stringify({message:'计算服务繁忙，请稍后重试。'}));return;}
    busy=true;
    try {
      req.setEncoding('utf8');
      req.setTimeout(15000,()=>req.destroy());
      let body='';
      for await(const chunk of req){
        body+=chunk;
        if(Buffer.byteLength(body)>65536){send(413,JSON.stringify({message:'请求超过64KB。'}));return;}
      }
      const output = JSON.parse(handler(req.method,route,body));
      if(output.log)console.log(JSON.stringify(output.log));
      send(output.code, typeof output.body==='string'?output.body:JSON.stringify(output.body),output.type);
    } catch(error) {
      console.error('Option Lab request failed',error.name);
      send(500,JSON.stringify({status:'error',message:'本轮计算未完成，请稍后重试。'}));
    } finally {busy=false;}
  }).listen(Number(process.env.PORT||9000),'0.0.0.0',()=>console.log('Option Lab ready'));
}
main().catch(error=>{console.error('Option Lab initialization failed',error.name);process.exit(1);});
