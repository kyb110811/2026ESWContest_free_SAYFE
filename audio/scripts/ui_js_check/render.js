const GLib = imports.gi.GLib;
const rd = f => imports.byteArray.toString(GLib.file_get_contents(f)[1]);
const code = rd("ui_script0.js"), scen = JSON.parse(rd("scen.json"));
function mk(tag){ const e={tag,children:[],dataset:{},style:{setProperty(){},removeProperty(){}},className:"",textContent:"",hidden:false,lang:"",
  classList:{_s:new Set(),add(c){this._s.add(c)},remove(c){this._s.delete(c)},toggle(c,f){f?this._s.add(c):this._s.delete(c)},contains(c){return this._s.has(c)}},
  append(...a){this.children.push(...a)},appendChild(c){this.children.push(c);return c},replaceChildren(...a){this.children=[...a]},
  addEventListener(){},setAttribute(){},getBoundingClientRect(){return {width:100,height:20}},querySelector(){return mk("x")},querySelectorAll(){return []},
  get scrollWidth(){return 0},get clientWidth(){return 0},get scrollHeight(){return 0},get clientHeight(){return 0},get offsetWidth(){return 0}};
  return e; }
const els={}; const document={getElementById:id=>els[id]??(els[id]=mk(id)),createElement:mk,addEventListener(){},querySelectorAll:()=>[],querySelector:()=>mk("q"),documentElement:mk("html"),body:mk("body"),fonts:{ready:Promise.resolve()}};
const win={addEventListener(){},innerWidth:1920,innerHeight:1080,requestAnimationFrame:f=>0,getComputedStyle:()=>({fontSize:"16px",getPropertyValue:()=>""})};
const noop=()=>0;
let api;
try{ api=new Function("document","window","fetch","setInterval","setTimeout","requestAnimationFrame","getComputedStyle","localStorage","console",
   code+"\n;return {renderMain,renderOutputs};")(document,win,()=>Promise.reject(new Error("no net")),noop,noop,noop,win.getComputedStyle,{getItem:()=>null,setItem(){}},{log(){}}); }
catch(e){ print("LOAD ERROR: "+e+"\n"+e.stack); imports.system.exit(1); }
const txt=e=>[e.textContent,...e.children.map(txt)].filter(Boolean).join(" | ");
for (const [name,b] of Object.entries(scen)) {
  els.outGrid=mk("outGrid"); 
  try{ api.renderMain(b); api.renderOutputs(b,[]);
    print(`## ${name}\n  main : ${els.mainStatus.textContent} / ${els.mainTitle.textContent} / ${els.mainLoc.textContent}\n  title: ${els.outTitle.textContent}`);
    els.outGrid.children.forEach(c=>print(`  cell : [${c.dataset.tone}] ${txt(c)}`));
  }catch(e){ print(`## ${name} RENDER ERROR: ${e}\n${e.stack}`);}
}
