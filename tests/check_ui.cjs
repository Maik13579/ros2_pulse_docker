"use strict";
// Small DOM harness for view wiring and refresh-state regressions, without browser dependencies.
const vm=require('node:vm'),fs=require('node:fs'),assert=require('node:assert/strict');
class Element {
  constructor(tag){this.tagName=tag;this.children=[];this.parentNode=null;this.dataset={};this.listeners={};this.attributes={};this.style={};this.className='';this.value='';this._text='';this.open=false;}
  get textContent(){return this._text+this.children.map(c=>c.textContent).join('');}
  set textContent(value){this._text=String(value);this.children=[];}
  get firstChild(){return this.children[0]||null;}
  append(...items){for(const item of items){if(item.parentNode)item.parentNode.children=item.parentNode.children.filter(c=>c!==item);item.parentNode=this;this.children.push(item);}}
  prepend(item){item.parentNode=this;this.children.unshift(item);}
  replaceChildren(...items){for(const child of this.children)child.parentNode=null;this.children=[];this._text='';this.append(...items);}
  setAttribute(key,value){this.attributes[key]=String(value);}
  getAttribute(key){return this.attributes[key];}
  removeAttribute(key){delete this.attributes[key];}
  setCustomValidity(message){this.validationMessage=message;}
  reportValidity(){return !this.validationMessage;}
  addEventListener(name,fn){(this.listeners[name]??=[]).push(fn);}
  closest(tag){return this.tagName===tag?this:this.parentNode?.closest(tag)||null;}
  get classList(){return {contains:name=>this.className.split(' ').includes(name),toggle:(name,on)=>{const s=new Set(this.className.split(' ').filter(Boolean));if(on)s.add(name);else s.delete(name);this.className=[...s].join(' ');},add:name=>{this.className+=' '+name;}};}
}
const ids={};for(const id of ['tree','host-count','all-hosts','open-topology','open-expected-rates','expected-actions','metrics','scope','scope-filters','map-domain','domain','search','notice','content','row-count','connection','export','reset','close-map','warning-threshold','error-threshold','issues-only','ignore-stale','hide-zero-hz','hide-empty-processes','running-only'])ids['#'+id]=new Element('div');
ids['#ignore-stale'].checked=true;
ids['#connection span:last-child']=new Element('span');
const views=['processmap','containermap','hosts','pubs','subs','containers','processes','nodes','topics','endpoints','warnings','topology','graph','nodegraph'];
const tabs=views.map(view=>{const e=new Element('button');e.dataset.view=view;return e;});
const events={},entries=[null];let historyIndex=0;
const history={get state(){return entries[historyIndex];},replaceState(value){entries[historyIndex]=JSON.parse(JSON.stringify(value));},pushState(value){entries.splice(historyIndex+1);entries.push(JSON.parse(JSON.stringify(value)));historyIndex++;},back(){if(historyIndex>0){historyIndex--;events.popstate({state:entries[historyIndex]});}}};
const context={console,document:{body:new Element('body'),querySelector:s=>ids[s],querySelectorAll:()=>tabs,createElement:t=>new Element(t),createElementNS:(_,t)=>new Element(t)},fetch:()=>new Promise(()=>{}),setTimeout:()=>{},location:{origin:'http://monitor:8080'},history,addEventListener(name,handler){events[name]=handler;},Worker:class{postMessage(){}},};
vm.createContext(context);
vm.runInContext(fs.readFileSync('pulse_web/static/graphs.js','utf8'),context);
vm.runInContext(fs.readFileSync('pulse_web/static/expected-rates.js','utf8'),context);
vm.runInContext(fs.readFileSync('pulse_web/static/app.js','utf8'),context);
context.sample={hosts:[{host_id:'host-a',online:true,last_seen_s:0,snapshot:{containers:[{id:'one',name:'pubs',service:'pubs',errors:[],resources:{cpu_percent:2,memory_bytes:1048576},processes:[{pid:15,source_id:'host-a/one/15',status:'live',window:{domain_id:42,nodes:['/talker'],endpoints:[{node:'/talker',topic:'/scan',side:'pub',id:1,inter_hz:20,intra_hz:0}]}}]},{id:'two',name:'subs',service:'subs',errors:[],resources:{cpu_percent:42,memory_bytes:2097152},processes:[{pid:15,source_id:'host-a/two/15',status:'live',window:{domain_id:42,nodes:['/listener'],endpoints:[{node:'/listener',topic:'/scan',side:'recv',id:2,inter_hz:20,intra_hz:0}]}}]}]}}],endpoints:[{host:'host-a',container:'pubs',container_id:'one',source_id:'host-a/one/15',pid:15,node:'/talker',topic:'/scan',domain_id:42,side:'pub',id:1,inter_hz:20,intra_hz:0,status:'live'},{host:'host-a',container:'subs',container_id:'two',source_id:'host-a/two/15',pid:15,node:'/listener',topic:'/scan',domain_id:42,side:'recv',id:2,inter_hz:20,intra_hz:0,status:'live'}],topics:[]};
vm.runInContext('state=sample;render()',context);
function find(root,test){if(test(root))return root;for(const child of root.children){const found=find(child,test);if(found)return found;}return null;}
let details=find(ids['#tree'],e=>e.dataset.key==='one');
const summary=details.firstChild;
summary.listeners.click[0]({defaultPrevented:false,target:summary,preventDefault(){}});
assert.equal(details.open,true);
vm.runInContext('state.hosts[0].snapshot.containers[0].processes[0].window.ts_ns="200";render()',context);
assert.equal(find(ids['#tree'],e=>e.dataset.key==='one'),details,'rate refresh must keep the existing tree DOM');
vm.runInContext('state.hosts[0].snapshot.containers[0].processes[0].window.nodes.push("/new");render()',context);
assert.equal(find(ids['#tree'],e=>e.dataset.key==='one').open,true,'expansion must survive topology changes');
vm.runInContext('entityChoice={host:"host-a",container_id:"one",source_id:"host-a/one/15"}',context);
for(const view of views)vm.runInContext(`currentView=${JSON.stringify(view)};render()`,context);
vm.runInContext('currentView="containers";render()',context);
let table=ids['#content'].firstChild;
table.children[0].firstChild.children[5].listeners.click[0]();
table=ids['#content'].firstChild;
assert.equal(table.children[1].firstChild.children[0].textContent,'subs','CPU sorting must be numeric');
vm.runInContext('navigate({view:"nodegraph",source_id:"host-a/two/15",node:"/listener"})',context);
assert.equal(vm.runInContext('currentView',context),'nodegraph');
vm.runInContext('currentView="topics";document.querySelector("#search").value="/scan";render()',context);
const topicTable=ids['#content'].firstChild;
topicTable.children[1].firstChild.listeners.click[0]();
assert.equal(vm.runInContext('currentView',context),'graph');
assert(context.document.body.classList.contains('map-view'));
history.back();
assert.equal(vm.runInContext('currentView',context),'topics','browser Back must restore the topic list');
assert(!context.document.body.classList.contains('map-view'));
assert.equal(ids['#search'].value,'/scan','browser Back must restore filters');
context.svg=new Element('svg');context.fit=new Element('button');context.plus=new Element('button');context.minus=new Element('button');
context.svg.setAttribute('viewBox','0 0 100 100');let captures=0;
context.svg.hasPointerCapture=()=>false;context.svg.setPointerCapture=()=>{captures++;};context.svg.getBoundingClientRect=()=>({width:100,height:100});
vm.runInContext('makeInteractive(svg,fit,plus,minus,"pointer-test")',context);
context.svg.listeners.pointerdown[0]({button:0,clientX:10,clientY:10,pointerId:1});
assert.equal(captures,0,'a click must not capture the pointer and steal node/cluster navigation');
context.svg.listeners.pointermove[0]({clientX:20,clientY:20,pointerId:1});
assert.equal(captures,1,'dragging must still capture for panning');
const html=fs.readFileSync('pulse_web/static/index.html','utf8');
assert(!html.includes('data-view="graph"')&&!html.includes('data-view="nodegraph"'),'maps must be drill-down views');
console.log('UI DOM smoke: views, sorting, tree persistence, map navigation and browser Back passed');
ids['#search'].value='';ids['#domain'].value='42';
vm.runInContext('currentView="processes";render()',context);
let headers=ids['#content'].firstChild.children[0].firstChild.children.map(c=>c.textContent);
assert.equal(headers[0],'PID');assert(!headers.some(h=>h.includes('DOMAIN')));
assert(!ids['#tree'].textContent.includes('D42'),'selected domain must not repeat in the tree');
vm.runInContext('currentView="nodes";render()',context);
assert.equal(ids['#content'].firstChild.children[0].firstChild.firstChild.textContent,'NODE');
vm.runInContext('currentView="topics";render()',context);
assert.equal(ids['#content'].firstChild.children[0].firstChild.firstChild.textContent,'TOPIC');
ids['#domain'].value='';
vm.runInContext('currentView="hosts";render()',context);
let hostRow=ids['#content'].firstChild.children[1].firstChild;
assert.equal(hostRow.children[4].textContent,'44.00','host CPU sums its monitored containers');
assert.equal(hostRow.children[5].textContent,'3.00','host memory sums its monitored containers');
vm.runInContext('state.hosts[0].snapshot.containers[1].resources.cpu_percent=null;render()',context);
hostRow=ids['#content'].firstChild.children[1].firstChild;
assert.equal(hostRow.children[4].textContent,'—','missing samples must not become zero or a misleading partial sum');
assert.equal(hostRow.children[5].textContent,'3.00');
vm.runInContext('state.hosts[0].online=false;render()',context);
hostRow=ids['#content'].firstChild.children[1].firstChild;
assert.equal(hostRow.children[4].textContent,'—');assert.equal(hostRow.children[5].textContent,'—','offline host resources are not live');
vm.runInContext('state.hosts[0].online=true;currentView="processmap";entityChoice={host:"host-a",container_id:"one",source_id:"host-a/one/15"};render()',context);
let toggle=find(ids['#content'],e=>e.dataset.grouping==='host');
assert(toggle&&toggle.checked,'map boxes are shown by default');
toggle.checked=false;toggle.listeners.change[0]();
assert.equal(vm.runInContext('mapGrouping.host',context),false);
assert(!vm.runInContext('vizCache.get("processmap").packet.dot',context).includes('cluster_entity_host'));
vm.runInContext('navigate({view:"nodegraph",source_id:"host-a/two/15",node:"/listener"})',context);
toggle=find(ids['#content'],e=>e.dataset.grouping==='host');
assert.equal(toggle.checked,false,'box settings persist when navigating to another map');
assert(!vm.runInContext('vizCache.get("node").packet.dot',context).includes('cluster_node_host'));
toggle=find(ids['#content'],e=>e.dataset.grouping==='process');toggle.checked=false;toggle.listeners.change[0]();
assert(!vm.runInContext('vizCache.get("node").packet.dot',context).includes('cluster_node_process'));
vm.runInContext('state.warnings=[{...state.endpoints[1],key:"abc",kind:"receive_rate",severity:"warning",expected_hz:20,received_hz:15,deficit_percent:25,message:"Receive rate low"}];currentView="warnings";render()',context);
assert(ids['#content'].textContent.includes('Receive rate low'));
assert(ids['#content'].textContent.includes('Sub #2'));
assert.equal(vm.runInContext('issueIndex.hosts.get("host-a")',context),'warning');
assert.equal(vm.runInContext('issueIndex.nodes.has(nodeKey("host-a/one/15","/talker"))',context),false,'a sibling warning must not mark a healthy node');
ids['#issues-only'].checked=true;ids['#issues-only'].listeners.change[0]();
vm.runInContext('currentView="nodes";render()',context);
assert.equal(ids['#content'].firstChild.children[1].children.length,1,'issues-only filters the node list');
assert(!ids['#tree'].textContent.includes('/talker'));
vm.runInContext('currentView="topics";render()',context);
assert.equal(ids['#content'].firstChild.children[1].firstChild.children[3].textContent,'20.00','filtered topics retain healthy publishers for their total rate');
vm.runInContext('currentView="topology";render()',context);
assert(!vm.runInContext('vizCache.get("topology").packet.dot',context).includes('/talker'));
assert(vm.runInContext('vizCache.get("topology").packet.dot',context).includes('#eab96d'));
vm.runInContext('state.warnings[0].severity="error";render()',context);
assert(vm.runInContext('vizCache.get("topology").packet.dot',context).includes('#ed9187'));
vm.runInContext('currentView="warnings";render()',context);
find(ids['#content'],e=>e.tagName==='tbody').firstChild.listeners.click[0]();
assert.equal(vm.runInContext('currentView',context),'nodegraph','warnings open the affected node map');
ids['#warning-threshold'].value='15';ids['#error-threshold'].value='40';ids['#warning-threshold'].listeners.change[0]();
assert.equal(vm.runInContext('stateUrl()',context),'/api/v1/state?warning_percent=15&error_percent=40');
vm.runInContext('currentView="warnings";render()',context);
const requests=[];context.fetch=(path,options)=>{requests.push({path,options});return new Promise(()=>{});};
find(ids['#content'],e=>e.dataset.ignoreIssue==='abc').listeners.click[0]({stopPropagation(){}});
assert.equal(requests[0].path,'/api/v1/warnings/ignore');assert.equal(requests[0].options.body,'{"key":"abc"}');
vm.runInContext('state.warnings[0].ignored=true;render()',context);
assert.equal(vm.runInContext('issueIndex.hosts.size',context),0,'ignored issues remove ancestor colors');
assert.equal(vm.runInContext('issueRows().length',context),0,'ignored issues are excluded from active warning counts');
assert(ids['#content'].textContent.includes('No warnings'));
toggle=find(ids['#content'],e=>e.dataset.showIgnored==='true');toggle.checked=true;toggle.listeners.change[0]();
assert(ids['#content'].textContent.includes('Restore'));
find(ids['#content'],e=>e.dataset.ignoreIssue==='abc').listeners.click[0]({stopPropagation(){}});
assert.equal(requests[1].path,'/api/v1/warnings/ignored/abc');assert.equal(requests[1].options.method,'DELETE');
vm.runInContext('state.warnings=[{...state.warnings[0],key:"rate",ignored:false},{key:"stale",kind:"source_stale",host:"host-a",container:"pubs",container_id:"one",source_id:"host-a/one/15",pid:15,domain_id:42,nodes:["/talker","/new"],severity:"warning",message:"Process data stale"}];showIgnored=false;document.querySelector("#issues-only").checked=false;currentView="warnings";render()',context);
assert.equal(vm.runInContext('issueRows().length',context),1,'stale warnings are ignored by default');
assert.equal(vm.runInContext('issueIndex.nodes.has(nodeKey("host-a/one/15","/talker"))',context),false);
ids['#ignore-stale'].checked=false;ids['#ignore-stale'].listeners.change[0]();
assert.equal(vm.runInContext('issueRows().length',context),2);
assert.equal(vm.runInContext('issueIndex.nodes.get(nodeKey("host-a/one/15","/talker"))',context),'warning');
let field=find(ids['#content'],e=>e.dataset.cellKey==='warning/stale/nodes');
assert(field&&!field.open,'multi-node cells start collapsed');
field.firstChild.listeners.click[0]({preventDefault(){},stopPropagation(){}});
vm.runInContext('render()',context);
field=find(ids['#content'],e=>e.dataset.cellKey==='warning/stale/nodes');assert(field.open,'expanded cells survive data refreshes');
assert.equal(vm.runInContext('currentView',context),'warnings','expanding a field must not navigate away');
const warningsTable=find(ids['#content'],e=>e.className==='warnings-table');
assert.equal(warningsTable.children[0].firstChild.children.length,8,'warnings use compact location and rate columns');
assert(warningsTable.textContent.includes('20.00')&&warningsTable.textContent.includes('25.00% below'),'compact rates preserve expected, received, and deficit values');
vm.runInContext('currentView="processes";render()',context);
assert(find(ids['#content'],e=>e.dataset.cellKey==='process/host-a/one/15/nodes'));
assert(find(ids['#content'],e=>e.dataset.cellKey==='process/host-a/one/15/endpoints'));
assert(html.includes('id="ignore-stale" type="checkbox" checked'));
vm.runInContext('currentView="topology";render()',context);
context.alertAction=vm.runInContext('Object.values(PulseGraphs.topology(state.hosts,state.endpoints,mapExpansion,false,true,mapGrouping,issueIndex).actions).find(action=>action.view==="warnings"&&action.node==="/listener")',context);
assert(context.alertAction,'highlighted topology nodes link to their warnings');
vm.runInContext('navigate(alertAction)',context);
assert.equal(vm.runInContext('currentView',context),'warnings');
assert.equal(vm.runInContext('issueRows().length',context),1,'topology warning navigation selects only the affected node');
assert(ids['#scope'].textContent.includes('/listener'));
find(ids['#content'],e=>e.tagName==='button'&&e.textContent==='All warnings').listeners.click[0]();
assert.equal(vm.runInContext('issueRows().length',context),2);
context.badgeGroup=new Element('g');context.badgeGroup.getBBox=()=>({x:0,y:0,width:100,height:100});
vm.runInContext('addWarningBadge(badgeGroup,{host:"host-a",container_id:"one",source_id:"host-a/one/15",label:"PID 15"},"warning")',context);
context.badgeGroup.firstChild.listeners.click[0]({preventDefault(){},stopPropagation(){}});
assert.equal(vm.runInContext('issueRows().length',context),1,'a PID warning badge filters to that process');
assert.equal(vm.runInContext('issueRows()[0].key',context),'stale');
vm.runInContext('state.hosts.push({host_id:"host-b",online:true,last_seen_s:0,snapshot:{containers:[{id:"three",name:"other",errors:[],processes:[{pid:15,source_id:"host-b/three/15",status:"live",window:{domain_id:42,nodes:["/other"],endpoints:[]}}]}]}});navigate({view:"hosts",host:""})',context);
find(ids['#content'],e=>e.tagName==='tr'&&e.children[0]?.textContent==='host-a').listeners.click[0]();
assert.equal(vm.runInContext('currentView',context),'containers');
assert.equal(ids['#content'].firstChild.children[1].children.length,2,'host list drill-down excludes other hosts');
find(ids['#content'],e=>e.tagName==='tr'&&e.children[0]?.textContent==='pubs').listeners.click[0]();
assert.equal(vm.runInContext('currentView',context),'processes');assert.equal(vm.runInContext('containerFilter',context),'one');
assert.equal(ids['#content'].firstChild.children[1].children.length,1);
ids['#content'].firstChild.children[1].firstChild.listeners.click[0]();
assert.equal(vm.runInContext('currentView',context),'nodes');assert.equal(vm.runInContext('processFilter',context),'host-a/one/15');
assert.equal(ids['#content'].firstChild.children[1].children.length,2,'process drill-down shows only its nodes');
find(ids['#content'],e=>e.tagName==='tr'&&e.children[0]?.textContent==='/talker').listeners.click[0]();
assert.equal(vm.runInContext('currentView',context),'nodegraph');
history.back();assert.equal(vm.runInContext('currentView',context),'nodes');assert.equal(vm.runInContext('processFilter',context),'host-a/one/15');
history.back();assert.equal(vm.runInContext('currentView',context),'processes');assert.equal(vm.runInContext('containerFilter',context),'one');
assert.equal(vm.runInContext('processFilter',context),'');
find(ids['#scope-filters'],e=>e.tagName==='button'&&e.textContent==='pubs ×').listeners.click[0]();
assert.equal(vm.runInContext('containerFilter',context),'');assert.equal(ids['#content'].firstChild.children[1].children.length,2,'scope chips can clear the container filter');
context.mixedRows=[{...context.sample.endpoints[0],id:1,inter_hz:10,intra_hz:0},{...context.sample.endpoints[0],id:2,inter_hz:0,intra_hz:20},{...context.sample.endpoints[0],id:3,inter_hz:5,intra_hz:5},{...context.sample.endpoints[1],id:4,inter_hz:15,intra_hz:20}];
table=vm.runInContext('currentView="topics";renderTopics(mixedRows)',context);
assert.equal(table.children[1].firstChild.children[3].textContent,'35.00','publisher totals sum max per publisher, not max of path sums');
assert.equal(table.children[1].firstChild.children[4].textContent,'35.00 – 35.00','mixed receive paths add per subscription');


// List drill-down filters never constrain node/topic maps or unrelated list pages.
const beforeFilterRegression=JSON.parse(JSON.stringify(vm.runInContext('state',context)));
const endpoint=(host,container,source,node,topic,side,id,domain=42)=>({host,container,container_id:container,source_id:source,pid:id,node,topic,side,id,domain_id:domain,inter_hz:20,intra_hz:0,status:'live'});
const mapRows=[endpoint('host-a','local','local/1','/local_node','/shared','recv',1),endpoint('host-a','local','local/1','/local_node','/output','pub',2),endpoint('host-b','remote','remote/1','/remote_pub','/shared','pub',3),endpoint('host-b','remote','remote/1','/remote_sub','/shared','recv',4),endpoint('host-b','remote','remote/1','/remote_sub','/output','recv',5),endpoint('host-b','isolated','isolated/1','/other_domain_pub','/shared','pub',6,43)];
context.filterRegressionState={hosts:['host-a','host-b'].map(host=>({host_id:host,online:true,last_seen_s:0,snapshot:{containers:[...new Set(mapRows.filter(row=>row.host===host).map(row=>row.container_id))].map(id=>{
  const rows=mapRows.filter(row=>row.host===host&&row.container_id===id),first=rows[0];
  return {id,name:id,errors:[],processes:[{source_id:first.source_id,pid:first.pid,status:'live',window:{domain_id:first.domain_id,nodes:[...new Set(rows.map(row=>row.node)),...(host==='host-a'?['/empty_node']:[])],endpoints:rows}}]};
})}})),endpoints:mapRows,topics:[],warnings:[]};
vm.runInContext('state=filterRegressionState;document.querySelector("#domain").value="";document.querySelector("#search").value="";document.querySelector("#issues-only").checked=false;navigate({view:"hosts"})',context);
find(ids['#content'],e=>e.tagName==='tr'&&e.children[0]?.textContent==='host-a').listeners.click[0]();
assert.equal(vm.runInContext('hostFilter',context),'host-a');
assert.equal(ids['#scope'].textContent,'Containers','a host is a removable list filter, not the global page title');
let hostChip=find(ids['#scope-filters'],e=>e.dataset.scopeFilter==='host');assert(hostChip&&hostChip.textContent==='host-a ×');
hostChip.listeners.click[0]();
assert.equal(ids['#content'].firstChild.children[1].children.length,3,'clearing the host chip restores containers on every host');
const hostTree=find(ids['#tree'],e=>e.tagName==='details'&&e.dataset.key==='host-a');
find(hostTree.firstChild,e=>e.tagName==='button'&&e.textContent==='host-a').listeners.click[0]({preventDefault(){}});
assert.equal(vm.runInContext('hostFilter',context),'host-a','sidebar host links set an explicit local list filter');
find(ids['#metrics'],e=>e.classList.contains('metric')&&e.textContent.startsWith('Containers')).listeners.click[0]();
assert.equal(vm.runInContext('hostFilter',context),'');
assert.equal(ids['#content'].firstChild.children[1].children.length,3,'switching list pages does not inherit the previous host filter');
vm.runInContext('navigate({view:"nodes",filters:{host:"host-a",container_id:"local",source_id:"local/1"}})',context);
const nodeRenderer=context.PulseGraphs.node,topicRenderer=context.PulseGraphs.topic;
let lastNodeModel,lastTopicRows;
context.PulseGraphs.node=function(...args){lastNodeModel=nodeRenderer.apply(this,args);return lastNodeModel;};
context.PulseGraphs.topic=function(rows,...args){lastTopicRows=rows;return topicRenderer.call(this,rows,...args);};
find(ids['#content'],e=>e.tagName==='tr'&&e.children[0]?.textContent==='/local_node').listeners.click[0]();
assert.equal(vm.runInContext('hostFilter',context),'','node navigation does not set a host filter');
history.back();
assert.equal(vm.runInContext('processFilter',context),'local/1','Back restores the originating list filters');
vm.runInContext('navigate({view:"nodegraph",host:"host-a",source_id:"local/1",node:"/local_node"});hostFilter="host-b";containerFilter="isolated";processFilter="isolated/1";document.querySelector("#domain").value="43";document.querySelector("#search").value="no matching endpoints";document.querySelector("#issues-only").checked=true;render()',context);
assert(lastNodeModel.dot.includes('/shared')&&lastNodeModel.dot.includes('/output'),'node maps retain every input/output under all list filters');
assert.equal(ids['#scope-filters'].children.length,0,'list filter chips are absent from maps');
assert.equal(ids['#map-domain'].textContent,'Domain 42');assert.equal(ids['#map-domain'].style.display,'inline-flex','the map identifies its own domain when the list domain differs');
for(const topic of ['/shared','/output']){
  const action=Object.values(lastNodeModel.actions).find(action=>action.view==='graph'&&action.topic===topic);assert(action);
  context.topicClick=action;vm.runInContext('navigate(topicClick)',context);
  assert.equal(vm.runInContext('hostFilter',context),'');
  const expected=mapRows.filter(row=>row.topic===topic&&row.domain_id===42);
  assert.deepEqual(Array.from(lastTopicRows,row=>row.source_id+':'+row.id).sort(),expected.map(row=>row.source_id+':'+row.id).sort(),'clicking a node topic includes publishers and subscribers from all hosts');
  assert(lastTopicRows.some(row=>row.side==='pub')&&lastTopicRows.some(row=>row.side==='recv'));
  vm.runInContext('hostFilter="host-a";containerFilter="local";processFilter="local/1";document.querySelector("#search").value="not this topic";render()',context);
  assert.equal(lastTopicRows.length,expected.length,'an already-open topic map ignores subsequent filter changes');
  history.back();assert.equal(vm.runInContext('currentView',context),'nodegraph');
}
vm.runInContext('navigate({view:"nodegraph",source_id:"local/1",node:"/empty_node"})',context);
assert(lastNodeModel.dot.includes('/empty_node'),'nodes without endpoints remain viewable despite domain/search/issues filters');
vm.runInContext('navigate({view:"topology"});document.querySelector("#domain").value="";document.querySelector("#issues-only").checked=false;document.querySelector("#search").value="";render()',context);
assert.equal(vm.runInContext('hostFilter',context),'');
assert(vm.runInContext('vizCache.get("topology").packet.dot',context).includes('/remote_pub'),'topology does not inherit a previously clicked host');
context.PulseGraphs.node=nodeRenderer;context.PulseGraphs.topic=topicRenderer;
context.beforeFilterRegression=beforeFilterRegression;
vm.runInContext('state=beforeFilterRegression;hostFilter="";containerFilter="";processFilter="";currentView="topics";render()',context);
console.log('Filter regression: removable host chips, local list filters and complete node/topic maps across hosts passed');


// Zero-rate hiding is topic-wide and domain-aware, including the otherwise unfiltered maps.
const beforeZeroRateRegression=JSON.parse(JSON.stringify(vm.runInContext('state',context)));
const zeroRows=mapRows.map(row=>({...row}));
const zero=(host,container,source,node,topic,side,id,domain=42)=>({...endpoint(host,container,source,node,topic,side,id,domain),inter_hz:0,intra_hz:0});
zeroRows.push(zero('host-a','local','local/1','/local_node','/idle','pub',100),zero('host-a','local','local/1','/local_node','/idle','recv',101),zero('host-a','local','local/1','/local_node','/mixed','recv',102),endpoint('host-b','remote','remote/1','/remote_pub','/mixed','pub',103),{...zero('host-a','local','local/1','/local_node','/intra_only','pub',104),intra_hz:10},{...zero('host-a','local','local/1','/local_node','/receive_only','recv',105),intra_hz:12},zero('host-a','local','local/1','/local_node','/zero_domain','pub',106),endpoint('host-b','isolated','isolated/1','/other_domain_pub','/zero_domain','pub',107,43),{...endpoint('host-a','stale','stale/1','/stale_node','/stale_topic','pub',108),status:'stale'});
context.zeroRateState={hosts:['host-a','host-b'].map(host=>({host_id:host,online:true,last_seen_s:0,snapshot:{containers:[...new Set(zeroRows.filter(row=>row.host===host).map(row=>row.container_id))].map(id=>{
  const rows=zeroRows.filter(row=>row.host===host&&row.container_id===id),first=rows[0];
  return {id,name:id,errors:[],processes:[{source_id:first.source_id,pid:first.pid,status:first.status,window:{domain_id:first.domain_id,nodes:[...new Set(rows.map(row=>row.node))],endpoints:rows}}]};
})}})),endpoints:zeroRows,topics:[],warnings:[100,102].map(id=>({...zeroRows.find(row=>row.id===id),key:'zero-issue-'+id,kind:'expected_endpoint_rate',severity:'error',expected_rate:'20',expected_hz:20,received_hz:0,deviation_percent:100,message:'Receive rate low'})),expected_rates:{version:1,revision:'zero-rate-config',topics:{'/idle':{expected_rate:'20',pub:{},sub:{}},'/mixed':{expected_rate:'20',pub:{},sub:{}},'/never_seen':{expected_rate:'20',pub:{},sub:{}}}}};
vm.runInContext('state=zeroRateState;document.querySelector("#hide-zero-hz").checked=false;document.querySelector("#domain").value="";document.querySelector("#search").value="";document.querySelector("#issues-only").checked=false;navigate({view:"topics"})',context);
assert(ids['#content'].textContent.includes('/idle'),'zero-rate topics are shown by default');
ids['#hide-zero-hz'].checked=true;ids['#hide-zero-hz'].listeners.change[0]();
assert(!ids['#content'].textContent.includes('/idle'),'fully idle topics are hidden from the topic list');
assert(!vm.runInContext('visibleRows().some(row=>row.topic==="/stale_topic")',context),'stale samples do not keep an otherwise idle topic active');
assert(vm.runInContext('visibleRows().some(row=>row.topic==="/intra_only")',context),'intra-only publishing keeps a topic visible');
assert(vm.runInContext('visibleRows().some(row=>row.topic==="/receive_only")',context),'a topic with only observed subscriptions remains visible while receiving');
assert(!vm.runInContext('visibleRows().some(row=>row.topic==="/zero_domain"&&row.domain_id===42)',context));
assert(vm.runInContext('visibleRows().some(row=>row.topic==="/zero_domain"&&row.domain_id===43)',context),'activity in a different ROS domain does not activate a zero-rate topic');
vm.runInContext('navigate({view:"subs",filters:{host:"host-a"}})',context);
assert(vm.runInContext('visibleRows().some(row=>row.topic==="/mixed"&&row.inter_hz===0)',context),'an active remote publisher keeps a local zero-rate subscription visible');
vm.runInContext('navigate({view:"warnings"})',context);
assert.equal(vm.runInContext('issueRows().length',context),1);assert.equal(vm.runInContext('issueRows()[0].topic',context),'/mixed','delivery failures on active topics remain visible');
vm.runInContext('navigate({view:"processes"})',context);
assert(!ids['#content'].textContent.includes('/idle'),'process endpoint summaries also omit hidden topics');
vm.runInContext('navigate({view:"nodegraph",source_id:"local/1",node:"/local_node"})',context);
let zeroNodeDot=vm.runInContext('vizCache.get("node").packet.dot',context);
assert(!zeroNodeDot.includes('/idle')&&!zeroNodeDot.includes('/zero_domain'));
assert(zeroNodeDot.includes('/mixed')&&zeroNodeDot.includes('/intra_only')&&zeroNodeDot.includes('/receive_only'),'node maps retain active topics and their zero-rate endpoints');
vm.runInContext('navigate({view:"graph",topic:"/mixed",domain_id:42,scope:null})',context);
const mixedDot=vm.runInContext('vizCache.get("topic").packet.dot',context);
assert(mixedDot.includes('/remote_pub')&&mixedDot.includes('/local_node')&&mixedDot.includes('0.00 Hz'),'active topic maps retain a failed zero-rate subscriber');
assert(ids['#hide-zero-hz'].checked,'the toggle survives navigation');history.back();assert(ids['#hide-zero-hz'].checked,'browser Back preserves the toggle');
vm.runInContext('navigate({view:"graph",topic:"/idle",domain_id:42,scope:null})',context);
assert.equal(ids['#content'].firstChild.className,'empty','a fully idle topic cannot remain drawn in its topic map');
ids['#hide-zero-hz'].checked=false;ids['#hide-zero-hz'].listeners.change[0]();
assert.equal(ids['#content'].firstChild.className,'map-panel','turning the toggle off restores an open idle topic map');
vm.runInContext('navigate({view:"expected-rates"})',context);
assert(find(ids['#content'],e=>e.tagName==='details'&&e.dataset.rateTopic==='/idle'));
ids['#hide-zero-hz'].checked=true;ids['#hide-zero-hz'].listeners.change[0]();
assert(!find(ids['#content'],e=>e.tagName==='details'&&e.dataset.rateTopic==='/idle'));
assert(find(ids['#content'],e=>e.tagName==='details'&&e.dataset.rateTopic==='/mixed'));
ids['#hide-zero-hz'].checked=false;ids['#hide-zero-hz'].listeners.change[0]();
assert(find(ids['#content'],e=>e.tagName==='details'&&e.dataset.rateTopic==='/idle'),'hiding topics never removes their configured expectations');
vm.runInContext('navigate({view:"topics"})',context);
assert(ids['#content'].textContent.includes('/idle'),'turning the toggle off restores hidden list rows');
context.beforeZeroRateRegression=beforeZeroRateRegression;
vm.runInContext('state=beforeZeroRateRegression;currentView="topics";render()',context);
console.log('Zero-rate regression: lists/maps, domain isolation, cross-host activity and zero-rate failure visibility passed');


const beforeLanguageRegression=JSON.parse(JSON.stringify(vm.runInContext('state',context)));
vm.runInContext('state.hosts[0].snapshot.containers[0].processes[0].language="python";state.hosts[0].snapshot.containers[1].processes[0].language="cpp";for(const row of state.endpoints)row.language=row.side==="pub"?"python":"cpp";navigate({view:"processes"})',context);
let languageTable=ids['#content'].firstChild;
assert(find(languageTable,e=>e.classList.contains('lang-python')&&e.textContent==='py'));
assert(find(languageTable,e=>e.classList.contains('lang-cpp')&&e.textContent==='c++'));
vm.runInContext('navigate({view:"nodes"})',context);
let typedNode=find(ids['#content'],e=>e.tagName==='tr'&&e.children[0]?.textContent==='/talker');
assert(find(typedNode,e=>e.classList.contains('lang-python')),'node list inherits its owning process language');
assert(find(ids['#tree'],e=>e.classList.contains('lang-cpp')),'sidebar processes and nodes display language badges');
vm.runInContext('state.hosts[0].snapshot.containers[0].processes[0].language="mixed";for(const row of state.endpoints.filter(row=>row.source_id==="host-a/one/15"))row.language="mixed";render()',context);
assert(find(ids['#tree'],e=>e.classList.contains('lang-mixed')),'language refresh updates the tree without discarding its expansion state');
vm.runInContext('navigate({view:"nodegraph",source_id:"host-a/one/15",node:"/talker"})',context);
assert(vm.runInContext('vizCache.get("node").packet.dot',context).includes('#3b2b53'));
assert(find(ids['#content'],e=>e.className==='language-legend'),'graphs explain language colors using a compact legend');
context.beforeLanguageRegression=beforeLanguageRegression;
vm.runInContext('state=beforeLanguageRegression;currentView="topics";render()',context);
console.log('Language UI: process/node lists, tree refresh and graph colors passed');


const beforeProcessMetricRegression=JSON.parse(JSON.stringify(vm.runInContext('state',context)));
vm.runInContext('state.hosts[0].snapshot.containers[0].processes[0].language="python";state.hosts[0].snapshot.containers[0].processes[0].status="stale";state.hosts[0].snapshot.containers[0].processes[0].process_age_s=7980;state.hosts[0].snapshot.containers[0].processes[0].resources={cpu_percent:125.3,memory_bytes:134217728,threads:12,state:"S"};state.hosts[0].snapshot.containers[1].processes[0].resources={cpu_percent:32,memory_bytes:67108864,threads:4,state:"R"};document.querySelector("#domain").value="";navigate({view:"processes"})',context);
let metricTable=ids['#content'].firstChild,metricHeaders=metricTable.children[0].firstChild.children.map(header=>header.textContent);
assert.equal(metricHeaders.length,9,'the compact layout adds only one column while showing process metrics');
assert(!metricHeaders.includes('LANGUAGE')&&!metricHeaders.includes('HOST')&&!metricHeaders.includes('CONTAINER')&&!metricHeaders.includes('STATE'));
let metricRow=find(metricTable,e=>e.className==='process-location'&&e.textContent.includes('pubs')).parentNode;
assert(find(metricRow.children[0],e=>e.classList.contains('lang-python')),'language is next to the PID');
assert(metricRow.children[0].textContent.includes('STALE'),'Pulse freshness stays visible beside the process identity');
assert.equal(metricRow.children[metricHeaders.indexOf('CPU %')].textContent,'125.30');
assert.equal(metricRow.children[metricHeaders.indexOf('RAM MiB')].textContent,'128.00');
assert.equal(metricRow.children[metricHeaders.indexOf('THREADS')].textContent,'12');
assert.equal(metricRow.children[metricHeaders.indexOf('UPTIME')].textContent,'2h 13m');
assert.equal(vm.runInContext('formatUptime(90061)',context),'1d 1h');
assert.equal(vm.runInContext('formatUptime(null)',context),'—');
find(metricTable,e=>e.tagName==='th'&&e.textContent==='CPU %').listeners.click[0]();
assert(ids['#content'].firstChild.children[1].firstChild.children[1].textContent.includes('pubs'),'process CPU sorting is numeric');
vm.runInContext('state.hosts[0].snapshot.containers[0].processes[0].resources.cpu_percent=null;render()',context);
metricTable=ids['#content'].firstChild;
assert(metricTable.children[1].firstChild.children[1].textContent.includes('subs'),'unknown first CPU samples sort after measured values');
metricRow=find(metricTable,e=>e.className==='process-location'&&e.textContent.includes('pubs')).parentNode;
assert.equal(metricRow.children[metricHeaders.indexOf('CPU %')].textContent,'—');
assert.equal(metricRow.children[metricHeaders.indexOf('RAM MiB')].textContent,'128.00','a first CPU sample does not hide known RAM');
vm.runInContext('state.hosts[0].online=false;render()',context);
metricRow=find(ids['#content'],e=>e.className==='process-location'&&e.textContent.includes('pubs')).parentNode;
for(const name of ['CPU %','RAM MiB','THREADS'])assert.equal(metricRow.children[metricHeaders.indexOf(name)].textContent,'—','offline hosts do not advertise old metrics as live');
assert.equal(metricRow.children[metricHeaders.indexOf('UPTIME')].textContent,'—');
context.beforeProcessMetricRegression=beforeProcessMetricRegression;
vm.runInContext('state=beforeProcessMetricRegression;currentView="topics";render()',context);
console.log('Process metrics UI: compact columns, CPU sorting, freshness, uptime and offline handling passed');

const beforeEmptyProcessRegression=JSON.parse(JSON.stringify(vm.runInContext('state',context))),previousIgnoreStale=ids['#ignore-stale'].checked;
context.beforeEmptyProcessGrouping=JSON.parse(JSON.stringify(vm.runInContext('mapGrouping',context)));
const emptyProcesses=[
  {pid:500,nodes:[],endpoints:[]},
  {pid:501,nodes:['/idle_node'],endpoints:[]},
  {pid:502,nodes:[],endpoints:[{node:'/active_node',topic:'/active',side:'pub',id:1,inter_hz:20,intra_hz:0}]},
  {pid:503,nodes:[],endpoints:[{node:null,topic:'/anonymous',side:'pub',id:2,inter_hz:20,intra_hz:0}]}
].map(p=>({pid:p.pid,source_id:'empty-host/empty-container/'+p.pid,status:'live',window:{domain_id:42,nodes:p.nodes,endpoints:p.endpoints}}));
context.emptyProcessState={hosts:[{host_id:'empty-host',online:true,last_seen_s:0,snapshot:{containers:[{id:'empty-container',name:'empty-container',errors:[],processes:emptyProcesses}]}}],
  endpoints:emptyProcesses.flatMap(p=>p.window.endpoints.map(e=>({...e,host:'empty-host',container:'empty-container',container_id:'empty-container',source_id:p.source_id,pid:p.pid,domain_id:42,status:'live'}))),
  topics:[],warnings:[{key:'empty-stale',kind:'source_stale',host:'empty-host',container_id:'empty-container',source_id:emptyProcesses[0].source_id,severity:'warning',message:'Empty process stale'}]};
vm.runInContext('state=emptyProcessState;Object.assign(mapGrouping,{host:true,container:true,process:true});document.querySelector("#ignore-stale").checked=false;document.querySelector("#domain").value="";document.querySelector("#search").value="";navigate({view:"processes"})',context);
assert.equal(vm.runInContext('selectedProcesses().length',context),4,'processes without nodes remain visible by default');
ids['#hide-empty-processes'].checked=true;ids['#hide-empty-processes'].listeners.change[0]();
assert.equal(vm.runInContext('selectedProcesses().length',context),2);
assert(!ids['#tree'].textContent.includes('PID 500')&&!ids['#tree'].textContent.includes('PID 503'));
assert(ids['#tree'].textContent.includes('PID 501')&&ids['#tree'].textContent.includes('PID 502'),'both declared nodes and endpoint owners identify ROS processes');
assert.equal(vm.runInContext('issueRows().length',context),0,'hidden processes do not leave stale warnings');
assert.equal(vm.runInContext('shownEndpoints().length',context),1,'anonymous endpoints of hidden processes are omitted');
ids['#hide-zero-hz'].checked=true;ids['#hide-zero-hz'].listeners.change[0]();
assert.equal(vm.runInContext('selectedProcesses().length',context),2,'nodes with no endpoints stay visible when both toggles are enabled');
ids['#hide-zero-hz'].checked=false;ids['#hide-zero-hz'].listeners.change[0]();
vm.runInContext('navigate({view:"topology"})',context);
const emptyProcessDot=vm.runInContext('vizCache.get("topology").packet.dot',context);
assert(!emptyProcessDot.includes('PID 500')&&!emptyProcessDot.includes('PID 503'));
assert(emptyProcessDot.includes('PID 501')&&emptyProcessDot.includes('PID 502'));
history.back();assert(ids['#hide-empty-processes'].checked,'browser Back preserves the toggle');
vm.runInContext('navigate({view:"containermap",host:"empty-host",container_id:"empty-container"})',context);
assert(!vm.runInContext('vizCache.get("containermap").packet.dot',context).includes('PID 500'),'container maps omit hidden processes');
vm.runInContext('navigate({view:"processmap",host:"empty-host",source_id:"empty-host/empty-container/500"})',context);
assert.equal(ids['#content'].firstChild.className,'empty','an already selected empty process is hidden from its map');
vm.runInContext('state.hosts[0].snapshot.containers[0].processes[0].window.nodes.push("/new_node");navigate({view:"processes"})',context);
assert.equal(vm.runInContext('selectedProcesses().length',context),3,'a process appears as soon as its first node is reported');
ids['#hide-empty-processes'].checked=false;ids['#hide-empty-processes'].listeners.change[0]();
assert.equal(vm.runInContext('selectedProcesses().length',context),4,'turning the toggle off restores processes without deleting data');
context.beforeEmptyProcessRegression=beforeEmptyProcessRegression;ids['#ignore-stale'].checked=previousIgnoreStale;
vm.runInContext('state=beforeEmptyProcessRegression;Object.assign(mapGrouping,beforeEmptyProcessGrouping);currentView="topics";render()',context);
console.log('Empty-process toggle: list/tree/maps, endpoint ownership, idle nodes, warnings, refresh and browser Back passed');

context.runningState=JSON.parse(JSON.stringify(context.emptyProcessState));
const runningHost=context.runningState.hosts[0],runningContainer=runningHost.snapshot.containers[0];
runningContainer.state='running';runningContainer.processes[0].running=false;runningContainer.processes[0].status='exited';
runningContainer.processes[1].running=true;runningContainer.processes[1].status='stale';
const stoppedContainer={...JSON.parse(JSON.stringify(runningContainer)),id:'stopped-container',name:'stopped-container',state:'exited',errors:[{error:'Stopped'}]};
for(const p of stoppedContainer.processes)p.source_id='empty-host/stopped-container/'+p.pid;
runningHost.snapshot.containers.push(stoppedContainer);
const offlineHost=JSON.parse(JSON.stringify(runningHost));offlineHost.host_id='offline-host';offlineHost.online=false;offlineHost.snapshot.containers=[offlineHost.snapshot.containers[0]];
for(const p of offlineHost.snapshot.containers[0].processes)p.source_id='offline-host/empty-container/'+p.pid;
context.runningState.hosts.push(offlineHost);
context.runningState.endpoints=context.runningState.hosts.flatMap(h=>h.snapshot.containers.flatMap(c=>c.processes.flatMap(p=>p.window.endpoints.map(e=>({...e,host:h.host_id,container:c.name,container_id:c.id,source_id:p.source_id,pid:p.pid,domain_id:42,status:p.status})))));
context.runningState.warnings.push(
  {key:'offline',kind:'host_offline',host:'offline-host',severity:'warning',message:'Host offline'},
  {key:'stopped',kind:'container_read',host:'empty-host',container_id:'stopped-container',severity:'warning',message:'Container stopped'},
  {key:'alive-stale',kind:'source_stale',host:'empty-host',container_id:'empty-container',source_id:runningContainer.processes[1].source_id,severity:'warning',message:'Alive process stale'},
  {key:'aggregate',kind:'expected_topic_rate',topic:'/active',domain_id:42,severity:'error',message:'Topic rate low',affected:runningContainer.processes.slice(0,2).map(p=>({host:'empty-host',container_id:'empty-container',source_id:p.source_id}))});
vm.runInContext('state=runningState;document.querySelector("#ignore-stale").checked=false;navigate({view:"processes"})',context);
ids['#running-only'].checked=true;ids['#running-only'].listeners.change[0]();
assert.equal(vm.runInContext('hostItems().length',context),1,'offline hosts are hidden');
assert.equal(vm.runInContext('containerItems().length',context),1,'stopped containers are hidden');
assert.equal(vm.runInContext('selectedProcesses().length',context),3,'exited processes are hidden');
assert(vm.runInContext('selectedProcesses().some(({process:p})=>p.status==="stale")',context),'stale Pulse data does not hide a running process');
assert(!ids['#tree'].textContent.includes('offline-host')&&!ids['#tree'].textContent.includes('stopped-container')&&!ids['#tree'].textContent.includes('PID 500'));
assert.equal(ids['#notice'].textContent,'','hidden sources do not leave offline or read-error banners');
assert(vm.runInContext('shownEndpoints().every(row=>row.host==="empty-host"&&row.container_id==="empty-container")',context));
assert.equal(vm.runInContext('issueRows().length',context),2,'warnings on running sources remain visible');
assert.equal(vm.runInContext('issueRows().find(issue=>issue.key==="aggregate").affected.length',context),1,'aggregate warnings omit hidden members');
vm.runInContext('navigate({view:"nodegraph",source_id:"offline-host/empty-container/502",node:"/active_node"})',context);
assert.equal(ids['#content'].firstChild.className,'empty','node maps respect running-only visibility');
vm.runInContext('navigate({view:"processes"})',context);history.back();
assert(ids['#running-only'].checked,'browser Back preserves running-only visibility');
ids['#hide-empty-processes'].checked=true;ids['#hide-empty-processes'].listeners.change[0]();
assert.equal(vm.runInContext('selectedProcesses().length',context),2,'visibility toggles combine');
ids['#hide-empty-processes'].checked=false;ids['#hide-empty-processes'].listeners.change[0]();
ids['#running-only'].checked=false;ids['#running-only'].listeners.change[0]();
assert.equal(vm.runInContext('selectedProcesses().length',context),12,'turning the toggle off restores hidden sources');
ids['#ignore-stale'].checked=previousIgnoreStale;
vm.runInContext('state=beforeEmptyProcessRegression;currentView="topics";render()',context);
console.log('Running-only toggle: offline hosts, stopped containers, exited processes, stale running sources, warnings and maps passed');

(async()=>{
  context.expectedConfig={version:1,revision:'initial',topics:{'/scan':{expected_rate:'20',pub:{'/talker':'20'},sub:{'/listener':'20','/absent':'10'}}}};
  vm.runInContext('state.expected_rates=expectedConfig;state.warnings=[];document.querySelector("#domain").value="";document.querySelector("#issues-only").checked=false;navigate({view:"expected-rates"})',context);
  assert.equal(ids['#scope'].textContent,'Expected Rates');
  let topic=find(ids['#content'],e=>e.tagName==='details'&&e.dataset.rateTopic==='/scan');
  assert(topic&&!topic.open);topic.firstChild.listeners.click[0]({target:topic.firstChild,preventDefault(){}});
  vm.runInContext('render()',context);
  assert.equal(find(ids['#content'],e=>e.tagName==='details'&&e.dataset.rateTopic==='/scan').open,true,'topic expansion survives live updates');
  const page=ids['#content'].firstChild;
  let rate=find(page,e=>e.tagName==='input'&&e.dataset.rateTopic==='/scan');
  rate.value='25';rate.listeners.input[0]();vm.runInContext('render()',context);
  assert.equal(ids['#content'].firstChild,page,'polls keep editable fields in place');
  assert.equal(find(page,e=>e.tagName==='input'&&e.dataset.rateTopic==='/scan').value,'25');
  assert(page.textContent.includes('0.00 HzMISSING'),'unknown node rules display zero without a warning');
  assert(page.textContent.includes('20.00 Hz · D42'),'rates remain per domain');
  vm.runInContext('state.endpoints.push({...state.endpoints[1],id:99,inter_hz:8,intra_hz:0});state.warnings=[{...state.endpoints[1],id:99,kind:"expected_endpoint_rate",configured:true,severity:"error",key:"expected",received_hz:8,expected_hz:20,expected_rate:"20",direction:"low",deviation_percent:60,message:"Receive rate low"}];render()',context);
  const rule=find(page,e=>e.className==='rate-rule rate-error');
  assert(rule&&rule.textContent.includes('/listener')&&rule.textContent.includes('8.00 – 20.00'),'same-node subscriptions show individual rates, never their sum');
  assert(find(rule,e=>e.tagName==='details'&&e.textContent.includes('#99')),'individual endpoint IDs are inspectable');
  topic=find(page,e=>e.tagName==='details'&&e.dataset.rateTopic==='/scan');
  assert.equal(topic.children[1].className,'rate-issues','warning lines appear above the publisher/subscriber columns');
  assert.equal(topic.children[2].className,'rate-columns');
  vm.runInContext('state.endpoints.push({...state.endpoints[1],node:"/unconfigured_sub",id:100,inter_hz:5});state.warnings.push({...state.warnings[0],node:"/unconfigured_sub",id:100,key:"unlisted",received_hz:5},{...state.warnings[0],topic:"/other_topic",key:"other-topic"});render()',context);
  let issueLine=find(page,e=>e.dataset.rateIssue==='unlisted');
  assert(issueLine&&issueLine.textContent.includes('Sub /unconfigured_sub #100')&&issueLine.textContent.includes('5.00 / 20 Hz'),'topic defaults expose failing subscribers without a configured node rule');
  assert(!find(page,e=>e.dataset.rateNode==='/unconfigured_sub'),'displaying a warning does not create an editable rule');
  issueLine.listeners.click[0]();
  assert.equal(vm.runInContext('currentView',context),'warnings');
  assert.equal(vm.runInContext('issueRows().length',context),1,'warning navigation selects the exact endpoint issue');
  assert.equal(vm.runInContext('issueRows()[0].key',context),'unlisted');
  history.back();
  assert.equal(vm.runInContext('currentView',context),'expected-rates');
  assert.equal(find(page,e=>e.tagName==='input'&&e.dataset.rateTopic==='/scan').value,'25','warning navigation preserves unsaved fields');
  assert(topic.open,'warning navigation preserves topic expansion');
  vm.runInContext('state.warnings.find(issue=>issue.key==="unlisted").ignored=true;render()',context);
  assert(!find(page,e=>e.dataset.rateIssue==='unlisted'),'ignored issues disappear from the inline warning lines');
  vm.runInContext('state.warnings.find(issue=>issue.key==="unlisted").ignored=false;state.warnings.push({...state.warnings[0],domain_id:43,key:"other-domain"});render()',context);
  assert(find(page,e=>e.dataset.rateIssue==='other-domain'),'all-domain mode includes warnings from each domain');
  ids['#domain'].value='42';vm.runInContext('render()',context);
  assert(!find(page,e=>e.dataset.rateIssue==='other-domain'),'inline warnings honor the selected domain');
  assert(!find(page,e=>e.dataset.rateIssue==='unlisted').textContent.includes('D42'),'selected domain does not repeat in warning lines');
  assert(!find(page,e=>e.className==='rate-current'&&e.textContent.includes('D42')),'selected domain does not repeat in rate cells');
  let nodeRate=find(page,e=>e.dataset.rateNode==='/listener');
  nodeRate.value='20';nodeRate.listeners.input[0]();
  let resolveSave;const savedRequests=[];
  context.fetch=(path,options)=>{
    savedRequests.push({path,options});
    if(path==='/api/v1/expected-rates')return new Promise(resolve=>{resolveSave=resolve;});
    return Promise.resolve({ok:true,json:async()=>vm.runInContext('state',context)});
  };
  const pending=find(ids['#expected-actions'],e=>e.dataset.saveRates==='true').listeners.click[0]();
  assert.equal(savedRequests[0].path,'/api/v1/expected-rates');
  const sent=JSON.parse(savedRequests[0].options.body);assert.equal(sent.topics['/scan'].expected_rate,'25');
  nodeRate.value='21';nodeRate.listeners.input[0]();
  resolveSave({ok:true,json:async()=>({...sent,revision:'saved'})});await pending;
  assert(ids['#expected-actions'].textContent.includes('newer edits'),'in-flight saves preserve subsequent edits');
  assert.equal(nodeRate.value,'21');
  const pendingAgain=find(ids['#expected-actions'],e=>e.dataset.saveRates==='true').listeners.click[0]();
  const last=JSON.parse(savedRequests.at(-1).options.body);assert.equal(last.revision,'saved');assert.equal(last.topics['/scan'].sub['/listener'],'21');
  resolveSave({ok:true,json:async()=>({...last,revision:'saved2'})});await pendingAgain;
  assert(find(ids['#expected-actions'],e=>e.dataset.saveRates==='true').disabled,'successful save clears dirty state');
  let add=find(ids['#content'],e=>e.tagName==='form'&&e.children[0]?.placeholder==='Topic name');
  add.children[0].value='/new_topic';add.children[1].value='';add.listeners.submit[0]({preventDefault(){}});
  topic=find(ids['#content'],e=>e.tagName==='details'&&e.dataset.rateTopic==='/new_topic');assert(topic&&topic.open,'new unknown topics are editable and expanded');
  add=find(topic,e=>e.tagName==='form');add.children[0].value='/new_node';add.children[1].value='10-15';add.listeners.submit[0]({preventDefault(){}});
  assert(find(ids['#content'],e=>e.dataset.rateNode==='/new_node'),'manual names are accepted alongside autocomplete suggestions');
  vm.runInContext('state.hosts=[];state.endpoints=[];render()',context);
  assert(ids['#content'].textContent.includes('/new_topic'),'configuration remains available without agents');
  console.log('Expected Rates UI: editing, per-endpoint display, missing nodes, persistence requests and concurrent edits passed');

  context.lifecycle=JSON.parse(JSON.stringify(context.sample));
  vm.runInContext('state=lifecycle;state.warnings=[];hostFilter="";containerFilter="";processFilter="";document.querySelector("#domain").value="";document.querySelector("#search").value="";document.querySelector("#issues-only").checked=false;document.querySelector("#running-only").checked=false;document.querySelector("#hide-empty-processes").checked=false;document.querySelector("#hide-zero-hz").checked=false;currentView="nodes";render()',context);
  const removedNode=vm.runInContext('state.endpoints[0].node',context);
  const retainedSource=vm.runInContext('state.endpoints[0].source_id',context);
  assert(ids['#content'].textContent.includes(removedNode),'the node must be visible before removal');
  context.removedNode=removedNode;context.retainedSource=retainedSource;
  vm.runInContext('state.endpoints=state.endpoints.filter(row=>row.source_id!==retainedSource);for(const host of state.hosts)for(const container of host.snapshot.containers)for(const process of container.processes)if(process.source_id===retainedSource){process.running=true;process.status="live";process.window.nodes=[];process.window.endpoints=[];}render()',context);
  for(const view of ['nodes','pubs','subs']){
    vm.runInContext(`currentView=${JSON.stringify(view)};render()`,context);
    assert(!ids['#content'].textContent.includes(removedNode),'removed entities must disappear from '+view);
  }
  vm.runInContext('currentView="processes";render()',context);
  assert(ids['#content'].textContent.includes('15'),'an empty component process can remain running');
  assert(!ids['#tree'].textContent.includes(removedNode),'removed nodes must leave the sidebar too');
  console.log('Lifecycle UI: removed entities leave lists/sidebar while their process remains running');
})().catch(error=>{console.error(error);process.exitCode=1;});
