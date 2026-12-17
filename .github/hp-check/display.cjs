// Exercise the real Jekyll output with all requests intercepted, including analytics.
const {chromium}=require('playwright');
const fs=require('node:fs');
const path=require('node:path');
const assert=require('node:assert/strict');
const site='https://masaya-ochiai.github.io';
const live=process.argv[2]==='--live';
const html=fs.realpathSync(process.argv[live?3:2]);
const shots=!live&&process.argv[3] && path.resolve(process.argv[3]);
const responses=new Map();
let visits=0;
if(shots){
  assert(!shots.startsWith(html+path.sep) && shots!==html);
  fs.mkdirSync(shots,{recursive:true});
}
function locate(url){
  const name=decodeURIComponent(new URL(url).pathname);
  const file=path.resolve(html,'.'+name+(name.endsWith('/')?'index.html':''));
  if(!file.startsWith(html+path.sep))return;
  for(const f of [file,file+'.html']){
    if(fs.existsSync(f)&&fs.statSync(f).isFile()&&fs.realpathSync(f).startsWith(html+path.sep))return f;
  }
}
(async()=>{
  const browser=await chromium.launch({headless:true,...(process.env.HP_BROWSER?{executablePath:process.env.HP_BROWSER}:{})});
  try{
    const publications=live ? fs.readdirSync(path.join(html,'_publications')).filter(x=>x.endsWith('.md')).map(x=>{
      const source=fs.readFileSync(path.join(html,'_publications',x),'utf8');
      const paths=Array.from(source.matchAll(/^permalink: (\/publication\/[a-z0-9-]+)\r?$/gm),m=>m[1]);
      assert.equal(paths.length,1);
      return paths[0];
    }) : fs.readdirSync(path.join(html,'publication')).filter(x=>x.endsWith('.html')).map(x=>'/publication/'+x.slice(0,-5));
    assert(publications.length>=3 && new Set(publications).size===publications.length);
    const urls=['/publications/','/service/','/sitemap/','/','/media/','/404.html',...publications];
    for(const width of [1440,390]){
      const context=await browser.newContext({viewport:{width,height:width>600?1000:844},serviceWorkers:'block',reducedMotion:'reduce'});
      const missing=new Set();
      await context.route('**/*',async r=>{
        const url=r.request().url();
        if(new URL(url).origin!==site||r.request().method()!=='GET')return r.abort();
        if(live){
          try{
            if(!responses.has(url)){
              assert(++visits<=120);
              const response=await r.fetch({maxRedirects:0,maxRetries:0,timeout:12000});
              assert(response.status()===200 && response.url()===url);
              const content=await response.body();
              assert(content.length>0 && content.length<=10000000);
              responses.set(url,{body:content,contentType:response.headers()['content-type']});
              await response.dispose();
            }
            return r.fulfill(responses.get(url));
          }catch(_){missing.add(new URL(url).pathname);return r.abort();}
        }
        const file=locate(url);
        if(!file){missing.add(new URL(url).pathname);return r.abort();}
        await r.fulfill({path:file});
      });
      const page=await context.newPage();
      for(const url of urls){
        const response=await page.goto(site+url,{waitUntil:'load',timeout:15000});
        assert(response.ok());
        await page.evaluate(()=>document.fonts.ready);
        const state=await page.evaluate(()=>{
          const heading=document.querySelector('h1.page__title');
          const section=document.querySelector('section.page__content');
          const visible=e=>e&&e.getBoundingClientRect().height>0&&e.getBoundingClientRect().width>0;
          const over=[...section.querySelectorAll('p,li,h3,a')].filter(e=>visible(e)&&e.getBoundingClientRect().right>innerWidth+1);
          return [!!(visible(heading)&&visible(section)&&section.textContent.trim()),document.documentElement.scrollWidth-innerWidth,over.length,Array.from(document.images).filter(i=>!i.naturalWidth).length];
        });
        assert(state[0]&&state[1]<=1&&!state[2]&&!state[3],width+' '+url+' '+JSON.stringify(state));
        const height=await page.evaluate(async()=>{
          window.scrollTo(0,document.documentElement.scrollHeight);
          await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
          const bottom=document.querySelector('section.page__content').getBoundingClientRect().bottom;
          const top=document.querySelector('.page__footer').getBoundingClientRect().top;
          window.scrollTo(0,0);
          if(bottom>top+1) throw Error('Footer obstructs end of article');
          return document.documentElement.scrollHeight;
        });
        if(shots && (url.startsWith('/publication')||['/service/','/sitemap/'].includes(url))){
          const name=url.split('/').filter(Boolean).pop();
          const viewport=page.viewportSize();
          // Keep the fixed footer at the end of a tall capture without changing CSS.
          await page.setViewportSize({width,height});
          await page.screenshot({path:path.join(shots,name+'-'+width+'.png'),animations:'disabled'});
          await page.setViewportSize(viewport);
        }
      }
      assert.equal(missing.size,0,'Missing local resources: '+[...missing].join(', '));
      console.log('Viewport',width,'OK',urls.length,'pages');
      await context.close();
    }
  } finally { await browser.close(); }
})().catch(e=>{console.error(e.message.slice(0,240));process.exitCode=1;});
