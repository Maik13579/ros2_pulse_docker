"use strict";
const $ = selector => document.querySelector(selector);
let state = {hosts: [], endpoints: [], topics: [], warnings: []};
let currentView = "topics", hostFilter = "",containerFilter="",processFilter="", topicChoice = "",entityChoice={},warningScope={};
const mapViews=["graph","nodegraph","topology","processmap","containermap"];
const treeExpansion = new Map();
const mapExpansion = new Map(), tableSorting = new Map();
const cellExpansion=new Map();
const mapGrouping={host:true,container:true,process:true};
let topologyConnections=false;
let treeSignature = "";
let warningPercent=10,errorPercent=30,showIgnored=false,issueIndex={};
const severityRank={warning:1,error:2};
const containerKey=(host,id)=>JSON.stringify([host,id]);
const nodeKey=(source,node)=>JSON.stringify([source,node]);
const endpointKey=row=>JSON.stringify([row.source_id,row.side,row.id]);
const issuesOnly=()=>$("#issues-only").checked;
const ignoreStale=()=>$("#ignore-stale").checked;
const hideZeroHz=()=>$("#hide-zero-hz").checked;
const hideEmptyProcesses=()=>$("#hide-empty-processes").checked;
const runningOnly=()=>$("#running-only").checked;
let activeTopicKeys=new Set(),hiddenProcessIds=new Set(),hiddenHostIds=new Set(),hiddenContainerKeys=new Set();
const sourceVisible=source=>!hiddenHostIds.has(source.host)&&!hiddenContainerKeys.has(containerKey(source.host,source.container_id))&&!hiddenProcessIds.has(source.source_id);
const endpointTopicKey=row=>topicKey({...row,scope:row.domain_id===null?row.source_id:null});
const topicVisible=row=>!hideZeroHz()||activeTopicKeys.has(endpointTopicKey(row));
const shownEndpoints=()=>hideZeroHz()||hideEmptyProcesses()||runningOnly()?state.endpoints.filter(row=>sourceVisible(row)&&topicVisible(row)):state.endpoints;
function shownIssues(){
  return (state.warnings||[]).flatMap(issue=>{
    if(!sourceVisible(issue))return [];
    if(!issue.affected?.length)return [issue];
    const affected=issue.affected.filter(sourceVisible);return affected.length?[{...issue,affected}]:[];
  });
}
const worst=(...levels)=>levels.filter(Boolean).sort((a,b)=>severityRank[b]-severityRank[a])[0];
function matchesIssueScope(issue,scope){
  if(scope.topic&&issue.topic!==scope.topic)return false;
  if(scope.key&&issue.key!==scope.key)return false;
  if(issue.affected?.length)return issue.affected.some(member=>matchesIssueScope({...issue,...member,affected:undefined},scope));
  for(const key of ['host','container_id','source_id','node'])if(scope[key]&&issue[key]&&issue[key]!==scope[key])return false;
  if(scope.node&&issue.nodes?.length&&!issue.nodes.includes(scope.node))return false;
  return !Object.hasOwn(scope,'domain_id')||!Object.hasOwn(issue,'domain_id')||scope.domain_id===issue.domain_id;
}
const listScope=()=>({host:hostFilter,container_id:containerFilter,source_id:processFilter});
function updateIssueIndex(){
  const fresh=()=>Object.fromEntries(['hosts','containers','processes','nodes','topics','endpoints'].map(key=>[key,new Map()])),direct=fresh();issueIndex=fresh();
  const mark=(map,key,level)=>{if(level)map.set(key,worst(map.get(key),level));};
  const domain=$("#domain").value;
  for(const issue of shownIssues().flatMap(issue=>issue.affected?.length?issue.affected.map(member=>({...issue,...member,affected:undefined})):issue)){
    if(issue.ignored||(ignoreStale()&&issue.kind==='source_stale')||(issue.topic&&!topicVisible(issue)))continue;
    if(!matchesIssueScope(issue,listScope()))continue;
    if(domain&&Object.hasOwn(issue,'domain_id')&&domainLabel(issue.domain_id)!==domain)continue;
    const level=issue.severity;
    if(issue.topic)mark(issueIndex.topics,topicKey({...issue,scope:issue.domain_id===null?issue.source_id:null}),level);
    if(issue.side&&Object.hasOwn(issue,'id'))mark(direct.endpoints,endpointKey(issue),level);
    else if(issue.source_id)mark(direct.processes,issue.source_id,level);
    else if(issue.container_id)mark(direct.containers,containerKey(issue.host,issue.container_id),level);
    else mark(direct.hosts,issue.host,level);
    mark(issueIndex.hosts,issue.host,level);
    if(issue.container_id)mark(issueIndex.containers,containerKey(issue.host,issue.container_id),level);
    if(issue.source_id)mark(issueIndex.processes,issue.source_id,level);
  }
  for(const host of state.hosts)for(const container of host.snapshot.containers){
    const containerLevel=worst(direct.hosts.get(host.host_id),direct.containers.get(containerKey(host.host_id,container.id)));
    mark(issueIndex.containers,containerKey(host.host_id,container.id),containerLevel);
    for(const process of container.processes){
      const level=worst(containerLevel,direct.processes.get(process.source_id));mark(issueIndex.processes,process.source_id,level);
      for(const node of new Set([...(process.window.nodes||[]),...process.window.endpoints.map(e=>e.node).filter(Boolean)]))mark(issueIndex.nodes,nodeKey(process.source_id,node),level);
    }
  }
  for(const row of state.endpoints){
    const level=worst(direct.hosts.get(row.host),direct.containers.get(containerKey(row.host,row.container_id)),direct.processes.get(row.source_id),direct.endpoints.get(endpointKey(row)));
    mark(issueIndex.endpoints,endpointKey(row),level);mark(issueIndex.nodes,nodeKey(row.source_id,row.node),level);
    mark(issueIndex.topics,topicKey({...row,scope:row.domain_id===null?row.source_id:null}),level);
  }
}
function issueRows(includeIgnored=false){const domain=$("#domain").value,query=$("#search").value.toLowerCase();return shownIssues().filter(issue=>(includeIgnored||!issue.ignored)&&(!ignoreStale()||issue.kind!=='source_stale')&&(!issue.topic||topicVisible(issue))&&matchesIssueScope(issue,listScope())&&matchesIssueScope(issue,warningScope)&&(!domain||!Object.hasOwn(issue,'domain_id')||domainLabel(issue.domain_id)===domain)&&(!query||[issue.host,issue.container,issue.node,issue.nodes?.join(' '),issue.topic,issue.message].some(value=>(value||'').toLowerCase().includes(query)))).sort((a,b)=>severityRank[b.severity]-severityRank[a.severity]);}
function issuePill(level){return pill(level==='error'?'ERROR':'WARNING',level);}
const element = (tag, text, cls) => {const e = document.createElement(tag); if (text !== undefined) e.textContent = text; if (cls) e.className = cls; return e;};
const hz = value => value === null || value === undefined ? "—" : Number(value).toFixed(2);
const endpointHz=row=>row.side==='pub'?Math.max(row.inter_hz,row.intra_hz):row.inter_hz+row.intra_hz;
const domainLabel = value => value === null || value === undefined ? "?" : String(value);
const topicKey = t => JSON.stringify([t.domain_id, t.topic, t.scope]);

function visibleRows() {
  const rows=shownEndpoints();
  if(currentView==='graph'||currentView==='nodegraph')return rows;
  const query = $("#search").value.toLowerCase(), domain = $("#domain").value;
  return rows.filter(r => (!hostFilter || r.host === hostFilter) &&
    (!containerFilter||r.container_id===containerFilter)&&(!processFilter||r.source_id===processFilter)&&
    (!domain || domainLabel(r.domain_id) === domain) &&
    (!query || [r.topic, r.node, r.container, r.host].some(s => (s || "").toLowerCase().includes(query))));
}
function summarize(rows) {
  const groups = new Map();
  for (const r of rows) {
    const scope = r.domain_id === null ? r.source_id : null;
    const key = topicKey({...r, scope});
    if (!groups.has(key)) groups.set(key, {domain_id:r.domain_id, topic:r.topic, scope, pubs:[], subs:[], stale:0});
    const g = groups.get(key);
    if (r.status !== "live") g.stale++; else (r.side === "pub" ? g.pubs : g.subs).push(r);
  }
  return [...groups.values()].sort((a,b) => domainLabel(a.domain_id).localeCompare(domainLabel(b.domain_id)) || a.topic.localeCompare(b.topic));
}
function shownHosts(){
  return hideZeroHz()||hideEmptyProcesses()||runningOnly()?state.hosts.filter(h=>!hiddenHostIds.has(h.host_id)).map(h=>({...h,snapshot:{...h.snapshot,containers:h.snapshot.containers.filter(c=>!hiddenContainerKeys.has(containerKey(h.host_id,c.id))).map(c=>({...c,processes:c.processes.filter(p=>!hiddenProcessIds.has(p.source_id)).map(p=>({...p,window:{...p.window,endpoints:p.window.endpoints.filter(row=>topicVisible({...row,domain_id:p.window.domain_id??null,source_id:p.source_id}))}}))}))}})):state.hosts;
}
function domainHosts(){
  const domain=$("#domain").value,hosts=shownHosts();
  if(!domain)return hosts;
  return hosts.map(h=>({...h,snapshot:{...h.snapshot,containers:h.snapshot.containers.map(c=>({...c,processes:c.processes.filter(p=>domainLabel(p.window.domain_id)===domain)})).filter(c=>c.processes.length)}})).filter(h=>h.snapshot.containers.length);
}
function scopedHosts(){return domainHosts().filter(host=>!hostFilter||host.host_id===hostFilter).map(host=>({...host,snapshot:{...host.snapshot,containers:host.snapshot.containers.filter(container=>!containerFilter||container.id===containerFilter).map(container=>({...container,processes:container.processes.filter(process=>!processFilter||process.source_id===processFilter)})).filter(container=>!processFilter||container.processes.length)}})).filter(host=>(!containerFilter&&!processFilter)||host.snapshot.containers.length);}
function renderScopeFilters(){
  const chips=[];
  if(hostFilter&&!mapViews.includes(currentView)){
    const host=element('button',hostFilter+' ×','scope-filter');host.title='Clear host, container and process filters';host.dataset.scopeFilter='host';host.addEventListener('click',()=>navigate({view:currentView,filters:{}}));chips.push(host);
  }
  if(!mapViews.includes(currentView))for(const host of state.hosts)for(const container of host.snapshot.containers){
    if(container.id!==containerFilter)continue;
    const button=element('button',container.name+' ×','scope-filter');button.title='Clear container and process filters';button.addEventListener('click',()=>navigate({view:currentView,filters:{host:hostFilter}}));chips.push(button);
    const process=container.processes.find(process=>process.source_id===processFilter);
    if(process){const clear=element('button',`PID ${process.pid} ×`,'scope-filter');clear.title='Clear process filter';clear.addEventListener('click',()=>navigate({view:currentView,filters:{host:hostFilter,container_id:containerFilter}}));chips.push(clear);}
  }
  $('#scope-filters').replaceChildren(...chips);
}
function renderTree() {
  const treeHosts=domainHosts().filter(h=>!issuesOnly()||issueIndex.hosts.has(h.host_id));
  $("#all-hosts").classList.toggle("selected",currentView==='hosts'&&!hostFilter);
  $("#open-topology").classList.toggle("selected",currentView==="topology");
  $("#open-expected-rates").classList.toggle("selected",currentView==="expected-rates");
  const signature=$("#domain").value+"|"+issuesOnly()+"|"+JSON.stringify([...issueIndex.nodes])+"|"+JSON.stringify(treeHosts.map(h=>[h.host_id,h.online,h.snapshot.collection_error,
    h.snapshot.containers.map(c=>[c.id,c.errors.length,c.processes.map(p=>[p.source_id,p.status,p.language,p.window.nodes,p.window.endpoints.map(e=>e.node)])])]));
  if(signature===treeSignature)return;
  treeSignature=signature;
  const root = element("div");
  const branch = (key, title, defaultOpen=false) => {const d = element("details"); d.dataset.key=key; d.open=treeExpansion.has(key)?treeExpansion.get(key):defaultOpen; const s=element("summary"); s.append(title); s.addEventListener("click",event=>{if(event.defaultPrevented||event.target.closest("button"))return;event.preventDefault();d.open=!d.open;treeExpansion.set(key,d.open);}); d.append(s); return d;};
  for (const host of treeHosts) {
    const title = element("button", host.host_id); title.addEventListener("click", e => {e.preventDefault(); navigate({view:"containers",filters:{host:host.host_id}});});
    const d = branch(host.host_id, title, true); d.className="tree-host";
    const dot=element("span", undefined, "dot"); if (!host.online || host.snapshot.collection_error) dot.style.background="var(--amber)";
    d.firstChild.prepend(dot); d.firstChild.append(element("span", host.online ? `${host.snapshot.containers.length}` : "OFFLINE", "tree-count"));
    if(!host.online)d.firstChild.append(removeButton(`/api/v1/hosts/${encodeURIComponent(host.host_id)}`,`Remove ${host.host_id}`));
    const children=element("div", undefined,"tree-children");
    if (host.snapshot.collection_error) children.append(element("div","Docker unavailable","tree-node"));
    for (const c of host.snapshot.containers) {
      if(issuesOnly()&&!issueIndex.containers.has(containerKey(host.host_id,c.id)))continue;
      const containerLink=element("button",c.name);containerLink.addEventListener("click",event=>{event.preventDefault();navigate({view:"containermap",host:host.host_id,container_id:c.id});});
      const cd=branch(c.id,containerLink);
      if(!host.online||!c.processes.some(p=>p.status==="live"))cd.firstChild.append(removeButton(`/api/v1/hosts/${encodeURIComponent(host.host_id)}/containers/${encodeURIComponent(c.id)}`,`Remove ${c.name}`));
      const procs=element("div",undefined,"tree-children");
      for (const p of c.processes) {
        if(issuesOnly()&&!issueIndex.processes.has(p.source_id))continue;
        const processLink=element("button",`PID ${p.pid}${$("#domain").value?"":" · D"+domainLabel(p.window.domain_id)}`);processLink.addEventListener("click",event=>{event.preventDefault();navigate({view:"processmap",host:host.host_id,source_id:p.source_id,container_id:c.id});});
        if(PulseGraphs.languages[p.language])processLink.append(languageBadge(p.language));
        const pd=branch(p.source_id,processLink);
        const nodes=element("div",undefined,"tree-children");
        const names=new Set([...(p.window.nodes||[]), ...p.window.endpoints.map(e=>e.node).filter(Boolean)]);
        for(const name of names){if(issuesOnly()&&!issueIndex.nodes.has(nodeKey(p.source_id,name)))continue;const link=element("button",name,"tree-node tree-link");if(PulseGraphs.languages[p.language])link.append(languageBadge(p.language));link.addEventListener("click",()=>navigate({view:"nodegraph",host:host.host_id,source_id:p.source_id,node:name}));nodes.append(link);}
        pd.append(nodes); procs.append(pd);
      }
      if(c.errors.length) procs.append(element("div",`${c.errors.length} read error(s)`,"tree-node"));
      cd.append(procs); children.append(cd);
    }
    d.append(children); root.append(d);
  }
  $("#tree").replaceChildren(...root.children);
  $("#host-count").textContent=String(treeHosts.length);
}
function removeButton(path,label){const button=element("button","×","remove-source");button.title=label;button.setAttribute("aria-label",label);button.addEventListener("click",event=>{event.preventDefault();event.stopPropagation();removeData(path);});return button;}
const stateUrl=()=>`/api/v1/state?warning_percent=${warningPercent}&error_percent=${errorPercent}`;
async function removeData(path){try{const response=await fetch(path,{method:"DELETE"});if(!response.ok){const error=await response.json();throw Error(error.error);}state=await(await fetch(stateUrl())).json();if(!state.hosts.some(h=>h.host_id===hostFilter))hostFilter="";treeSignature="";render();}catch(error){$("#notice").textContent=error.message;}}
function renderMetrics(rows) {
  const values=[["Hosts",hostItems().length,"hosts"],["Containers",containerItems().length,"containers"],
    ["Processes",selectedProcesses().length,"processes"],["Nodes",nodeItems(rows).length,"nodes"],
    ["Topics",summarize(rows).filter(g=>!issuesOnly()||issueIndex.topics.has(topicKey(g))).length,"topics"],["Pubs",rows.filter(r=>r.side==="pub"&&(!issuesOnly()||issueIndex.endpoints.has(endpointKey(r)))).length,"pubs"],
    ["Subs",rows.filter(r=>r.side==="recv"&&(!issuesOnly()||issueIndex.endpoints.has(endpointKey(r)))).length,"subs"],["Warnings",issueRows().length,"warnings"]];
  $("#metrics").replaceChildren(...values.map(([label,count,view])=>{const e=element("button",undefined,"metric"+(currentView===view?" active":""));e.setAttribute("aria-pressed",String(currentView===view));e.addEventListener("click",()=>navigate({view}));e.append(element("span",label,"label"),element("strong",String(count)));return e;}));
}
function makeTable(headers, rows, rowFunction) {
  const hidden=$("#domain").value?headers.map((header,index)=>["DOMAIN","DOMAINS"].includes(header)?index:-1).filter(index=>index>=0):[];
  headers=headers.filter((_,index)=>!hidden.includes(index));
  const table=element("table"), head=element("thead"), hr=element("tr"), body=element("tbody");
  const sorting=tableSorting.get(currentView),items=rows.map(rowFunction);
  for(const row of items)row.replaceChildren(...[...row.children].filter((_,index)=>!hidden.includes(index)));
  headers.forEach((h,index)=>{const th=element("th",h+(sorting?.key===h?(sorting.desc?" ↓":" ↑"):""));th.tabIndex=0;th.className="sortable";const sort=()=>{tableSorting.set(currentView,{key:h,desc:sorting?.key===h?!sorting.desc:true});render();};th.addEventListener("click",sort);th.addEventListener("keydown",e=>{if(e.key==="Enter")sort();});hr.append(th);}); head.append(hr);
  if(sorting&&headers.includes(sorting.key)){const index=headers.indexOf(sorting.key),desc=sorting.desc;items.sort((a,b)=>{const ac=a.children[index],bc=b.children[index],av=ac.dataset.sortValue??ac.textContent,bv=bc.dataset.sortValue??bc.textContent;if(ac.classList.contains("numeric")){const x=parseFloat(av),y=parseFloat(bv);if(!Number.isFinite(x))return Number.isFinite(y)?1:0;if(!Number.isFinite(y))return -1;return (x-y)*(desc?-1:1);}return av.localeCompare(bv)*(desc?-1:1);});}
  items.forEach(row=>body.append(row));table.append(head,body);return table;
}
const cell=(text,cls)=>element("td",text,cls);
const pill=(text,cls="")=>element("span",text,`pill ${cls}`);
function languageBadge(language){const info=PulseGraphs.languages[language],badge=pill(info?.label||'?','language-badge lang-'+(info?language:'unknown'));badge.title=info?'ROS client libraries detected in the owning process':'Process language unavailable';return badge;}
function languageCell(language){const value=cell();value.append(languageBadge(language));return value;}
function listCell(values,key,label="nodes",collapseSingle=false){
  const result=cell(undefined,"wrap-cell topic-name"),items=values.filter(Boolean);result.dataset.sortValue=items.join(", ");
  if(!items.length||(items.length===1&&!collapseSingle)){result.textContent=items[0]||"—";return result;}
  const details=element("details",undefined,"cell-list"),summary=element("summary",`${items.length} ${items.length===1?label.replace(/s$/,""):label}`),content=element("div");
  details.dataset.cellKey=key;details.open=cellExpansion.get(key)||false;
  summary.addEventListener("click",event=>{event.preventDefault();event.stopPropagation();details.open=!details.open;cellExpansion.set(key,details.open);});
  details.addEventListener("click",event=>event.stopPropagation());
  for(const item of items)content.append(element("div",item));details.append(summary,content);result.append(details);return result;
}
function empty(title, detail, command=false) {
  const box=element("div",undefined,"empty"), icon=element("div","⌁","empty-icon");
  box.append(icon,element("h2",title));if(detail)box.append(element("p",detail));
  if(command) box.append(element("code",`pulse_docker agent --server ${location.origin} --host-id HOST_NAME`));
  return box;
}
function renderTopics(rows) {
  const groups=summarize(rows).filter(group=>!issuesOnly()||issueIndex.topics.has(topicKey(group)));
  return makeTable(["TOPIC","DOMAIN","PUBS / SUBS","PUBLISH Hz","SUB RANGE Hz","STATUS"], groups, g=>{
    const tr=element("tr",undefined,"topic-row");tr.tabIndex=0;
    const open=()=>navigate({view:"graph",topic:g.topic,domain_id:g.domain_id,scope:g.scope});
    tr.addEventListener("click",open);tr.addEventListener("keydown",e=>{if(e.key==="Enter")open();});
    const total=g.pubs.length?g.pubs.reduce((sum,publisher)=>sum+endpointHz(publisher),0):null;
    const range=values=>values.length?`${hz(Math.min(...values))} – ${hz(Math.max(...values))}`:"—";
    const publish=cell(hz(total),"numeric"),receive=cell(range(g.subs.map(endpointHz)),"numeric");
    publish.title=`Inter: ${hz(g.pubs.length?g.pubs.reduce((sum,pub)=>sum+pub.inter_hz,0):null)} Hz; Intra: ${hz(g.pubs.length?g.pubs.reduce((sum,pub)=>sum+pub.intra_hz,0):null)} Hz`;
    receive.title=`Inter: ${range(g.subs.map(sub=>sub.inter_hz))} Hz; Intra: ${range(g.subs.map(sub=>sub.intra_hz))} Hz`;
    const domain=cell();domain.append(pill(`D${domainLabel(g.domain_id)}`));
    const status=cell(),level=issueIndex.topics.get(topicKey(g));status.append(level?issuePill(level):pill(g.stale?`${g.stale} stale`:"LIVE",g.stale?"stale":""));
    tr.append(cell(g.topic,"topic-name"),domain,cell(`${g.pubs.length} / ${g.subs.length}`,"numeric"),publish,receive,status);return tr;
  });
}
function renderEndpoints(rows) {
  if(issuesOnly())rows=rows.filter(row=>issueIndex.endpoints.has(endpointKey(row)));
  const subject=currentView==="pubs"?"PUBLISHER":currentView==="subs"?"SUBSCRIBER":"NODE";
  return makeTable([subject,"SIDE / ID","TOPIC","HOST / CONTAINER","PID","LANGUAGE","DOMAIN","INTER Hz","INTRA Hz","STATUS"],rows,r=>{
    const tr=element("tr"),side=cell(),status=cell(),level=issueIndex.endpoints.get(endpointKey(r));side.append(pill(`${r.side} #${r.id}`,r.side));status.append(level?issuePill(level):pill(r.status.toUpperCase(),r.status==="live"?"":"stale"));
    const source=cell();source.append(element("div",r.host),element("div",r.container,"muted"));
    const nodeCell=cell(undefined,"topic-name"),nodeLink=element("button",r.node||"Unknown owner","inline-link");nodeLink.disabled=!r.node;nodeLink.addEventListener("click",()=>navigate({view:"nodegraph",host:r.host,source_id:r.source_id,node:r.node}));nodeCell.append(nodeLink);
    const topicCell=cell(undefined,"topic-name"),topicLink=element("button",r.topic,"inline-link");topicLink.addEventListener("click",()=>navigate({view:"graph",topic:r.topic,domain_id:r.domain_id,scope:r.domain_id===null?r.source_id:null}));topicCell.append(topicLink);
    tr.append(nodeCell,side,topicCell,source,cell(String(r.pid),"numeric"),languageCell(r.language),cell(domainLabel(r.domain_id),"numeric"),cell(hz(r.inter_hz),"numeric"),cell(hz(r.intra_hz),"numeric"),status);return tr;
  });
}
function selectedProcesses(){
  const result=[],domain=$("#domain").value,query=$("#search").value.toLowerCase();
  for(const host of scopedHosts()){
    for(const container of host.snapshot.containers)for(const process of container.processes){
      if(issuesOnly()&&!issueIndex.processes.has(process.source_id))continue;
      if(domain&&domainLabel(process.window.domain_id)!==domain)continue;
      const names=[...new Set([...(process.window.nodes||[]),...process.window.endpoints.map(e=>e.node).filter(Boolean)])];
      if(query&&![host.host_id,container.name,String(process.pid),...names,...process.window.endpoints.map(e=>e.topic)].some(v=>v.toLowerCase().includes(query)))continue;
      result.push({host,container,process,names});
    }
  }return result;
}
function containerItems(){
  const query=$("#search").value.toLowerCase(),domain=$("#domain").value,items=[];
  for(const host of scopedHosts()){
    for(const c of host.snapshot.containers){
      if(issuesOnly()&&!issueIndex.containers.has(containerKey(host.host_id,c.id)))continue;
      const domains=[...new Set(c.processes.map(p=>domainLabel(p.window.domain_id)))];
      if(domain&&!domains.includes(domain))continue;
      if(query&&![host.host_id,c.name,c.service||""].some(v=>v.toLowerCase().includes(query)))continue;
      items.push({host,c,domains});
    }
  }
  return items;
}
function hostItems(){const query=$("#search").value.toLowerCase();return scopedHosts().filter(h=>(!issuesOnly()||issueIndex.hosts.has(h.host_id))&&(!query||h.host_id.toLowerCase().includes(query)));}
function renderHosts(){
  return makeTable(["HOST","STATUS","CONTAINERS","PROCESSES","CPU %","MEMORY MiB","LAST SEEN (s)",""],hostItems(),host=>{
    const row=element("tr",undefined,"topic-row"),status=cell(),remove=cell(),containers=host.snapshot.containers;
    const total=key=>host.online&&!host.snapshot.collection_error&&containers.length&&containers.every(c=>Number.isFinite(c.resources?.[key]))?containers.reduce((sum,c)=>sum+c.resources[key],0):null;
    const memoryBytes=total("memory_bytes"),cpu=cell(hz(total("cpu_percent")),"numeric"),memory=cell(hz(memoryBytes===null?null:memoryBytes/1048576),"numeric");
    cpu.title="Sum of monitored container CPU usage";memory.title="Sum of monitored container memory usage";
    row.addEventListener("click",()=>navigate({view:"containers",filters:{host:host.host_id}}));status.append(issueIndex.hosts.has(host.host_id)?issuePill(issueIndex.hosts.get(host.host_id)):pill(host.online?"ONLINE":"OFFLINE",host.online?"":"stale"));
    if(!host.online)remove.append(removeButton(`/api/v1/hosts/${encodeURIComponent(host.host_id)}`,`Remove ${host.host_id}`));
    row.append(cell(host.host_id),status,cell(String(containers.length),"numeric"),cell(String(containers.reduce((n,c)=>n+c.processes.length,0)),"numeric"),cpu,memory,cell(hz(host.last_seen_s),"numeric"),remove);return row;
  });
}

function renderContainers(){
  return makeTable(["CONTAINER","HOST","SERVICE","DOMAINS","PROCESSES","CPU %","MEMORY MiB","STATUS",""],containerItems(),({host,c,domains})=>{
    const row=element("tr",undefined,"topic-row"),live=host.online&&c.processes.some(p=>p.status==="live"),status=cell(),action=cell();
    row.addEventListener("click",()=>navigate({view:"processes",filters:{host:host.host_id,container_id:c.id}}));
    const level=issueIndex.containers.get(containerKey(host.host_id,c.id));status.append(level?issuePill(level):pill(live?"LIVE":host.online?"NO DATA":"OFFLINE",live?"":"stale"));
    if(!live)action.append(removeButton(`/api/v1/hosts/${encodeURIComponent(host.host_id)}/containers/${encodeURIComponent(c.id)}`,`Remove ${c.name}`));
    row.append(cell(c.name,"topic-name"),cell(host.host_id),cell(c.service||"—"),cell(domains.join(", ")),
      cell(String(c.processes.length),"numeric"),cell(hz(c.resources?.cpu_percent),"numeric"),
      cell(c.resources?hz(c.resources.memory_bytes/1048576):"—","numeric"),status,action);return row;
  });
}
function formatUptime(seconds){
  if(!Number.isFinite(seconds)||seconds<0)return '—';
  const value=Math.floor(seconds),days=Math.floor(value/86400),hours=Math.floor(value/3600)%24,minutes=Math.floor(value/60)%60;
  return days?`${days}d ${hours}h`:hours?`${hours}h ${minutes}m`:minutes?`${minutes}m ${value%60}s`:`${value}s`;
}
function renderProcesses(){
  const table=makeTable(["PID","LOCATION","DOMAIN","CPU %","RAM MiB","THREADS","UPTIME","NODES","ENDPOINTS"],selectedProcesses(),({host,container,process:p,names})=>{
    const row=element('tr',undefined,'topic-row'),pid=cell(undefined,'numeric process-identity'),identity=element('div',undefined,'process-pid'),freshness=element('div',undefined,'process-freshness');
    const resources=host.online?p.resources:null,level=issueIndex.processes.get(p.source_id);
    identity.append(element('strong',String(p.pid)),languageBadge(p.language));
    freshness.append(pill(p.status.toUpperCase(),p.status==='live'?'':'stale'));if(level)freshness.append(issuePill(level));
    pid.dataset.sortValue=String(p.pid);pid.append(identity,freshness);
    const location=cell(undefined,'process-location');location.append(element('div',host.host_id),element('div',container.name,'muted'));location.dataset.sortValue=host.host_id+'/'+container.name;
    const cpu=cell(hz(resources?.cpu_percent),'numeric'),memory=cell(hz(Number.isFinite(resources?.memory_bytes)?resources.memory_bytes/1048576:null),'numeric'),threads=cell(Number.isInteger(resources?.threads)?String(resources.threads):'—','numeric');
    cpu.title='Process CPU usage; 100% equals one CPU core';memory.title='Resident memory (RSS), including shared pages';
    const age=host.online?p.process_age_s:null,uptime=cell(formatUptime(age),'numeric process-uptime');
    uptime.dataset.sortValue=Number.isFinite(age)?String(age):'';uptime.title='Process uptime';
    const endpoints=listCell(p.window.endpoints.map(endpoint=>`${endpoint.side==='recv'?'Sub':'Pub'} #${endpoint.id} · ${endpoint.node||'Unknown owner'} · ${endpoint.topic}`),`process/${p.source_id}/endpoints`,'endpoints',true);endpoints.classList.add('numeric');endpoints.dataset.sortValue=String(p.window.endpoints.length);
    row.addEventListener('click',()=>navigate({view:'nodes',filters:{host:host.host_id,container_id:container.id,source_id:p.source_id}}));
    row.append(pid,location,cell(domainLabel(p.window.domain_id),'numeric'),cpu,memory,threads,uptime,listCell(names,`process/${p.source_id}/nodes`),endpoints);return row;
  });
  table.className='processes-table';return table;
}
function nodeItems(rows){
  const groups=new Map();
  for(const {host,container,process:p,names} of selectedProcesses())for(const name of names){const key=JSON.stringify([p.source_id,name]);groups.set(key,{host:host.host_id,container:container.name,pid:p.pid,node:name,source_id:p.source_id,domain_id:p.window.domain_id,language:p.language,status:p.status,pubs:0,subs:0});}
  for(const r of rows){const key=JSON.stringify([r.source_id,r.node]);if(!groups.has(key))groups.set(key,{...r,pubs:0,subs:0});groups.get(key)[r.side==="pub"?"pubs":"subs"]++;}
  return [...groups.values()].filter(row=>!issuesOnly()||issueIndex.nodes.has(nodeKey(row.source_id,row.node)));
}
function renderNodes(rows){
  return makeTable(["NODE","LANGUAGE","HOST","CONTAINER","PID","DOMAIN","PUBS","SUBS","STATUS"],nodeItems(rows),r=>{
    const row=element("tr",undefined,"topic-row"),status=cell(),level=issueIndex.nodes.get(nodeKey(r.source_id,r.node));status.append(level?issuePill(level):pill(r.status.toUpperCase(),r.status==="live"?"":"stale"));
    row.addEventListener("click",()=>navigate({view:"nodegraph",source_id:r.source_id,node:r.node}));
    row.append(cell(r.node||"Unknown owner","topic-name"),languageCell(r.language),cell(r.host),cell(r.container),cell(String(r.pid),"numeric"),cell(domainLabel(r.domain_id),"numeric"),cell(String(r.pubs),"numeric"),cell(String(r.subs),"numeric"),status);return row;
  });
}
function renderWarnings(){
  const issues=issueRows(showIgnored),panel=element("div",undefined,"warnings-panel"),controls=element("div",undefined,"warnings-controls"),label=element("label"),toggle=element("input");
  toggle.type="checkbox";toggle.checked=showIgnored;toggle.dataset.showIgnored="true";toggle.addEventListener("change",()=>{showIgnored=toggle.checked;render();});label.append(toggle,element("span",`Show ignored (${issueRows(true).filter(issue=>issue.ignored).length})`));controls.append(label);panel.append(controls);
  if(Object.keys(warningScope).length){const clear=element('button','All warnings','subtle');clear.addEventListener('click',()=>navigate({view:'warnings'}));controls.append(clear);}
  if(!issues.length){panel.append(empty("No warnings",""));return panel;}
  const table=makeTable(["LEVEL","NODE / ENDPOINT","TOPIC","LOCATION","DOMAIN","CURRENT / EXPECTED","ISSUE",""],issues,issue=>{
    const row=element("tr",undefined,"topic-row"+(issue.ignored?" ignored-issue":"")),level=cell(),topic=cell(undefined,"topic-name");level.append(issuePill(issue.severity));if(issue.ignored)level.append(pill("IGNORED","ignored"));
    const action=issue.node?{view:"nodegraph",host:issue.host,source_id:issue.source_id,node:issue.node}:issue.source_id?{view:"processmap",host:issue.host,container_id:issue.container_id,source_id:issue.source_id}:issue.container_id?{view:"containermap",host:issue.host,container_id:issue.container_id}:issue.topic?{view:"graph",topic:issue.topic,domain_id:issue.domain_id,scope:null}:{view:"containers",filters:{host:issue.host}};
    row.addEventListener("click",()=>navigate(action));
    if(issue.topic){const link=element("button",issue.topic,"inline-link");link.addEventListener("click",event=>{event.stopPropagation();navigate({view:"graph",topic:issue.topic,domain_id:issue.domain_id,scope:issue.domain_id===null?issue.source_id:null});});topic.append(link);}else topic.textContent="—";
    const names=issue.node?[issue.node+(issue.side?` · ${issue.side==='recv'?'Sub':'Pub'} #${issue.id}`:"")]:issue.nodes||[];
    const node=listCell(names,`warning/${issue.key}/nodes`),location=cell(),rate=cell(undefined,"numeric");
    location.append(element("div",issue.host||"All publishers"));if(issue.container)location.append(element("div",issue.container,"muted"));if(issue.pid!==undefined)location.append(element("div",`PID ${issue.pid}`,"muted"));
    if(issue.received_hz===undefined)rate.textContent="—";else rate.append(element("div",`${hz(issue.received_hz)} / ${issue.expected_rate||hz(issue.expected_hz)} Hz`),element("div",`${hz(issue.deviation_percent??issue.deficit_percent)}% ${issue.direction==='high'?'above':'below'}`,"muted"));
    const actionCell=cell(),ignore=element("button",issue.ignored?"Restore":"Ignore","subtle");ignore.dataset.ignoreIssue=issue.key;ignore.addEventListener("click",event=>{event.stopPropagation();setIgnored(issue.key,!issue.ignored);});actionCell.append(ignore);
    row.append(level,node,topic,location,cell(Object.hasOwn(issue,"domain_id")?domainLabel(issue.domain_id):"—","numeric"),rate,cell(issue.message),actionCell);return row;
  });table.className="warnings-table";panel.append(table);return panel;
}
async function setIgnored(key,ignored){try{const response=await fetch(ignored?"/api/v1/warnings/ignore":`/api/v1/warnings/ignored/${key}`,ignored?{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({key})}:{method:"DELETE"});if(!response.ok)throw Error((await response.json()).error);await loadState();}catch(error){$("#notice").textContent=error.message;}}
let nodeChoice="";
function routeState(){return {view:currentView,node:nodeChoice,topic:topicChoice,host:hostFilter,container:containerFilter,process:processFilter,warningScope,domain:$("#domain").value,search:$("#search").value,entity:entityChoice,issuesOnly:issuesOnly(),ignoreStale:ignoreStale(),hideZeroHz:hideZeroHz(),hideEmptyProcesses:hideEmptyProcesses(),runningOnly:runningOnly()};}
function restoreRoute(selected){currentView=selected.view||"topics";nodeChoice=selected.node||"";topicChoice=selected.topic||"";const filters=mapViews.includes(currentView)||currentView==='expected-rates'?{}:selected;hostFilter=filters.host||"";containerFilter=filters.container||"";processFilter=filters.process||"";warningScope=selected.warningScope||{};entityChoice=selected.entity||{};$("#domain").value=selected.domain||"";$("#search").value=selected.search||"";$("#issues-only").checked=Boolean(selected.issuesOnly);$("#ignore-stale").checked=selected.ignoreStale!==false;$("#hide-zero-hz").checked=Boolean(selected.hideZeroHz);$("#hide-empty-processes").checked=Boolean(selected.hideEmptyProcesses);$("#running-only").checked=Boolean(selected.runningOnly);render();}
function navigate(action){
  if(action.expand){mapExpansion.set(action.expand,action.open);viewBoxes.delete("topology");render();return;}
  const previous=routeState();history.replaceState({...history.state,...previous},"","#"+currentView);
  const filters=mapViews.includes(action.view)||action.view==='expected-rates'?{}:action.filters||{};
  hostFilter=filters.host||'';containerFilter=filters.container_id||'';processFilter=filters.source_id||'';
  if(action.filters||action.view==='expected-rates')$('#search').value='';
  warningScope=action.view==='warnings'?(action.warningScope||{}):{};
  if(action.warningScope)$('#search').value='';
  if(action.view==="processmap"||action.view==="containermap"){entityChoice={host:action.host,container_id:action.container_id,source_id:action.source_id};$("#search").value="";}
  if(action.view==="nodegraph"&&action.node){nodeChoice=JSON.stringify([action.source_id,action.node]);$("#search").value="";}
  if(action.view==="graph"&&action.topic){topicChoice=topicKey(action);$("#search").value="";}
  currentView=action.view;history.pushState({...routeState(),from:previous},"","#"+currentView);render();
}
function graphControls(view){const bar=element("div",undefined,"graph-top"),back=element("button","← "+view[0].toUpperCase()+view.slice(1),"subtle");back.addEventListener("click",()=>navigate({view}));bar.append(back);const legend=element("div",undefined,"transport-legend");legend.append(element("span","● Inter","transport-inter"),element("span","● Intra","transport-intra"));bar.append(legend);return bar;}
function renderGraph(rows) {
  rows=shownEndpoints();
  const chosen=summarize(rows).find(g=>topicKey(g)===topicChoice);if(!chosen)return empty("Topic unavailable","");
  $("#map-domain").textContent="Domain "+domainLabel(chosen.domain_id);$("#map-domain").style.display=$("#domain").value===domainLabel(chosen.domain_id)?"none":"inline-flex";
  const selected=rows.filter(r=>r.topic===chosen.topic&&r.domain_id===chosen.domain_id&&(!chosen.scope||r.source_id===chosen.scope));
  return renderViz(PulseGraphs.topic(selected,chosen.topic,chosen.domain_id,mapGrouping),`topic/${topicChoice}`,graphControls("topics"));
}
function renderNodeGraph(rows){
  rows=shownEndpoints();
  const choices=new Map();
  for(const host of shownHosts())for(const container of host.snapshot.containers)for(const p of container.processes){
    const names=new Set([...(p.window.nodes||[]),...p.window.endpoints.map(row=>row.node).filter(Boolean)]);
    for(const node of names){const identity={host:host.host_id,container:container.name,container_id:container.id,pid:p.pid,node,source_id:p.source_id,domain_id:p.window.domain_id,language:p.language};choices.set(JSON.stringify([p.source_id,node]),identity);}
  }
  for(const row of rows.filter(r=>r.node)){const key=JSON.stringify([row.source_id,row.node]),previous=choices.get(key);choices.set(key,{...previous,...row,language:row.language||previous?.language});}
  const chosen=choices.get(nodeChoice);if(!chosen)return empty("Node unavailable","");
  $("#map-domain").textContent="Domain "+domainLabel(chosen.domain_id);$("#map-domain").style.display=$("#domain").value===domainLabel(chosen.domain_id)?"none":"inline-flex";
  const selected=rows.filter(r=>r.source_id===chosen.source_id&&r.node===chosen.node);
  return renderViz(PulseGraphs.node(selected,chosen,mapGrouping),`node/${nodeChoice}`,graphControls("nodes"));
}
function renderEntityMap(rows){
  let chosen=null;
  for(const host of shownHosts())for(const container of host.snapshot.containers){
    if(entityChoice.host&&host.host_id!==entityChoice.host)continue;
    if(currentView==="containermap"&&container.id===entityChoice.container_id)chosen={host,container,processes:container.processes};
    if(currentView==="processmap"){const process=container.processes.find(p=>p.source_id===entityChoice.source_id);if(process)chosen={host,container,processes:[process]};}
  }
  if(!chosen)return empty("Source unavailable","");
  const {host,container}=chosen,processes=chosen.processes.filter(p=>!hiddenProcessIds.has(p.source_id)&&(!$("#domain").value||domainLabel(p.window.domain_id)===$("#domain").value));
  if(!processes.length)return empty("No matching processes","");
  const processIds=new Set(processes.map(p=>p.source_id));
  const selected=rows.filter(r=>r.host===host.host_id&&r.container_id===container.id&&processIds.has(r.source_id));
  $("#scope").textContent=currentView==="containermap"?container.name:"PID "+processes[0].pid;
  const back=currentView==="containermap"?"containers":"processes",key=currentView+"/"+JSON.stringify(entityChoice);
  return renderViz(PulseGraphs.entity(selected,{host:host.host_id,container:container.name,container_id:container.id},processes,!$("#domain").value,mapGrouping),key,graphControls(back));
}
const vizCache=new Map(),viewBoxes=new Map();let layoutWorker=null,layoutSequence=0,activeLayout=null,queuedLayout=null;
function makeInteractive(svg, fitButton, plus, minus, key) {
  const original=svg.getAttribute("viewBox").split(/\s+/).map(Number);
  let view=(viewBoxes.get(key)||original).slice(),drag=null,moved=false;
  const update=()=>{svg.setAttribute("viewBox",view.join(" "));viewBoxes.set(key,view.slice());};update();
  const zoom=(factor,x=.5,y=.5)=>{const width=view[2]*factor,height=view[3]*factor;if(width<20||width>original[2]*20)return;view=[view[0]+(view[2]-width)*x,view[1]+(view[3]-height)*y,width,height];update();};
  fitButton.addEventListener("click",()=>{view=original.slice();update();});
  plus.addEventListener("click",()=>zoom(.8));minus.addEventListener("click",()=>zoom(1.25));
  svg.addEventListener("wheel",event=>{event.preventDefault();const bounds=svg.getBoundingClientRect();zoom(event.deltaY>0?1.12:.89,(event.clientX-bounds.left)/bounds.width,(event.clientY-bounds.top)/bounds.height);},{passive:false});
  svg.addEventListener("pointerdown",event=>{if(event.button!==0)return;moved=false;drag={x:event.clientX,y:event.clientY,view:view.slice()};});
  svg.addEventListener("pointermove",event=>{if(!drag)return;const bounds=svg.getBoundingClientRect();const dx=event.clientX-drag.x,dy=event.clientY-drag.y;if(Math.abs(dx)+Math.abs(dy)>4){moved=true;if(!svg.hasPointerCapture(event.pointerId))svg.setPointerCapture(event.pointerId);}if(!moved)return;view=[drag.view[0]-dx*drag.view[2]/bounds.width,drag.view[1]-dy*drag.view[3]/bounds.height,view[2],view[3]];update();});
  svg.addEventListener("pointerup",event=>{drag=null;if(svg.hasPointerCapture(event.pointerId))svg.releasePointerCapture(event.pointerId);});svg.addEventListener("pointercancel",()=>{drag=null;});
  svg.addEventListener("click",event=>{if(moved){event.stopImmediatePropagation();event.preventDefault();}},true);
}
function requestLayout(packet){
  if(packet.complete||activeLayout===packet||queuedLayout===packet)return;
  if(activeLayout){queuedLayout=packet;return;}
  if(!layoutWorker){
    layoutWorker=new Worker("/layout-worker.js");
    layoutWorker.onmessage=event=>{const finished=activeLayout;activeLayout=null;if(finished){finished.complete=true;finished.done(event.data);}const next=queuedLayout;queuedLayout=null;if(next)requestLayout(next);};
    layoutWorker.onerror=()=>{const failed=activeLayout;activeLayout=null;if(failed){failed.complete=true;failed.done({error:"Graph renderer unavailable"});}layoutWorker.terminate();layoutWorker=null;const next=queuedLayout;queuedLayout=null;if(next)requestLayout(next);};
  }
  activeLayout=packet;layoutWorker.postMessage({id:packet.id,dot:packet.dot,engine:packet.engine});
}
function addWarningBadge(group,scope,level){
  const ns='http://www.w3.org/2000/svg',badge=document.createElementNS(ns,'g'),circle=document.createElementNS(ns,'circle'),text=document.createElementNS(ns,'text'),title=document.createElementNS(ns,'title'),bounds=group.getBBox();
  badge.setAttribute('class','warning-badge');badge.setAttribute('transform',`translate(${bounds.x+bounds.width-10} ${bounds.y+10})`);badge.setAttribute('role','button');badge.setAttribute('tabindex','0');badge.setAttribute('aria-label','View warnings for '+scope.label);
  circle.setAttribute('r','7');circle.setAttribute('fill',level==='error'?'#ed9187':'#eab96d');text.textContent='!';text.setAttribute('text-anchor','middle');text.setAttribute('dy','.35em');title.textContent='View warnings for '+scope.label;
  const open=event=>{event.preventDefault();event.stopPropagation();navigate({view:'warnings',warningScope:scope});};badge.addEventListener('click',open);badge.addEventListener('keydown',event=>{if(event.key==='Enter'||event.key===' ')open(event);});
  badge.append(title,circle,text);group.append(badge);
}
function renderViz(model,key,heading) {
  const dot=model.dot,signature=dot+JSON.stringify(model.actions)+JSON.stringify(mapGrouping),slot=key.split("/")[0],cached=vizCache.get(slot);
  if(cached&&cached.signature===signature&&cached.key===key){requestLayout(cached.packet);return cached.element;}
  const section=element("div",undefined,"map-panel"),controls=element("div",undefined,"topology-controls"),viewport=element("div",undefined,"graph-viewport");
  const grouping=element("div",undefined,"map-grouping");
  for(const [keyName,title] of [["host","Host"],["container","Container"],["process","PID"]]){
    const label=element("label"),checkbox=element("input");checkbox.type="checkbox";checkbox.checked=mapGrouping[keyName];checkbox.dataset.grouping=keyName;checkbox.title=`Show ${title} boxes`;
    checkbox.addEventListener("change",()=>{mapGrouping[keyName]=checkbox.checked;viewBoxes.clear();render();});label.append(checkbox,element("span",title));grouping.append(label);
  }
  controls.append(grouping);
  const fit=element("button","Fit","subtle"),plus=element("button","+","subtle"),minus=element("button","−","subtle");
  plus.setAttribute("aria-label","Zoom in");minus.setAttribute("aria-label","Zoom out");controls.append(fit,plus,minus);
  const languages=element('div',undefined,'language-legend');for(const language of Object.keys(PulseGraphs.languages))languages.append(languageBadge(language));heading.append(languages);
  viewport.append(element("div","Laying out…","map-empty"));section.append(heading,controls,viewport);vizCache.set(slot,{signature,key,element:section});
  const packet={id:++layoutSequence,dot,engine:model.engine||"dot",complete:false,done:data=>{
    if(data.error){viewport.replaceChildren(element("div",data.error,"map-empty"));return;}
    const svg=new DOMParser().parseFromString(data.svg,"image/svg+xml").documentElement;
    svg.removeAttribute("width");svg.removeAttribute("height");svg.setAttribute("role","img");if(slot==="topology")svg.classList.add("topology-svg");svg.setAttribute("aria-label",slot==='topic'?'Publishers and subscriptions':'Node subscriptions and publications');
    makeInteractive(svg,fit,plus,minus,key);viewport.replaceChildren(svg);
    for(const [id,action] of Object.entries(model.actions)){const group=svg.querySelector(`#${id}`);if(!group)continue;group.style.cursor="pointer";group.setAttribute("role","link");group.setAttribute("tabindex","0");group.addEventListener("click",event=>{event.stopPropagation();navigate(action);});group.addEventListener("keydown",event=>{if(event.key==="Enter"){event.preventDefault();navigate(action);}});if(action.expand&&action.warningScope)addWarningBadge(group,action.warningScope,action.severity);}
  }};
  vizCache.get(slot).packet=packet;requestLayout(packet);return section;
}
function renderTopology(rows){
  const allowed=new Set(selectedProcesses().map(p=>p.process.source_id)),filterOn=Boolean($("#domain").value||$("#search").value);
  const hosts=scopedHosts().filter(h=>!issuesOnly()||issueIndex.hosts.has(h.host_id)).map(host=>({...host,snapshot:{...host.snapshot,containers:host.snapshot.containers.map(container=>({...container,processes:container.processes.filter(process=>(!filterOn&&!issuesOnly())||allowed.has(process.source_id)).map(process=>issuesOnly()?{...process,window:{...process.window,nodes:(process.window.nodes||[]).filter(node=>issueIndex.nodes.has(nodeKey(process.source_id,node))),endpoints:process.window.endpoints.filter(endpoint=>issueIndex.nodes.has(nodeKey(process.source_id,endpoint.node)))}}:process)})).filter(container=>(!filterOn||container.processes.length)&&(!issuesOnly()||issueIndex.containers.has(containerKey(host.host_id,container.id))))}}));
  const selected=issuesOnly()?rows.filter(row=>allowed.has(row.source_id)&&issueIndex.nodes.has(nodeKey(row.source_id,row.node))):rows;
  const model=PulseGraphs.topology(hosts,selected,mapExpansion,topologyConnections,!$("#domain").value,mapGrouping,issueIndex);
  const controls=element("div",undefined,"graph-top");
  for(const [label,open] of [["Expand all",true],["Collapse all",false]]){const button=element("button",label,"subtle");button.addEventListener("click",()=>{for(const host of hosts){mapExpansion.set(`host/${host.host_id}`,open);for(const c of host.snapshot.containers){mapExpansion.set(`container/${host.host_id}/${c.id}`,open);for(const p of c.processes)mapExpansion.set(`process/${p.source_id}`,open);}}viewBoxes.delete("topology");render();});controls.append(button);}
  const label=element("label",undefined,"connections-toggle"),checkbox=element("input");checkbox.type="checkbox";checkbox.checked=topologyConnections;checkbox.addEventListener("change",()=>{topologyConnections=checkbox.checked;viewBoxes.delete("topology");render();});label.append(checkbox,element("span","Connections"));controls.append(label);
  return renderViz(model,"topology",controls);
}
function render() {
  hiddenProcessIds=new Set();hiddenHostIds=new Set();hiddenContainerKeys=new Set();
  const onlyRunning=runningOnly(),hideEmpty=hideEmptyProcesses();
  if(onlyRunning||hideEmpty)for(const host of state.hosts){
    if(onlyRunning&&!host.online)hiddenHostIds.add(host.host_id);
    for(const container of host.snapshot.containers){
      const hideContainer=hiddenHostIds.has(host.host_id)||(onlyRunning&&container.state&&container.state!=='running');
      if(hideContainer)hiddenContainerKeys.add(containerKey(host.host_id,container.id));
      for(const process of container.processes){
        if(hideContainer||(onlyRunning&&(process.running===false||process.status==='exited'))||(hideEmpty&&!(process.window.nodes||[]).some(Boolean)&&!process.window.endpoints.some(endpoint=>endpoint.node)))hiddenProcessIds.add(process.source_id);
      }
    }
  }
  activeTopicKeys=hideZeroHz()?new Set(state.endpoints.filter(row=>sourceVisible(row)&&row.status==='live'&&endpointHz(row)>0).map(endpointTopicKey)):new Set();
  $("#map-domain").style.display="none";
  document.body.classList.toggle("map-view",mapViews.includes(currentView));
  document.body.classList.toggle("expected-view",currentView==='expected-rates');
  updateIssueIndex();const rows=visibleRows();renderTree();renderMetrics(rows);
  let heading=({hosts:'Hosts',containers:'Containers',processes:'Processes',nodes:'Nodes',topics:'Topics',pubs:'Publishers',subs:'Subscribers',endpoints:'Endpoints',topology:'Topology'})[currentView]||'All hosts';
  if(currentView==="graph"){try{heading=JSON.parse(topicChoice)[1]||heading;}catch{}}
  if(currentView==="nodegraph"){try{heading=JSON.parse(nodeChoice)[1]||heading;}catch{}}
  if(currentView==="warnings")heading=warningScope.label?'Warnings · '+warningScope.label:'Warnings';
  if(currentView==='expected-rates')heading='Expected Rates';
  $("#scope").textContent=heading;
  renderScopeFilters();
  document.querySelectorAll("[data-view]").forEach(e=>e.classList.toggle("active",e.dataset.view===currentView));
  $("#row-count").textContent=`${summarize(rows).length} topic groups · ${rows.length} endpoints`;
  const hosts=shownHosts(),errors=hosts.flatMap(h=>h.snapshot.containers.flatMap(c=>c.errors.map(e=>`${h.host_id} / ${c.name}: ${e.error}`)));
  const offline=hosts.filter(h=>!h.online).length;
  $("#notice").textContent=errors.length?`${errors.length} read error(s). ${errors[0]}`:offline?`${offline} host(s) offline. Last measurements are shown as stale.`:"";
  ExpectedRates.actions();
  const content=currentView==='expected-rates'?ExpectedRates.render():!state.hosts.length?empty("No hosts","",true):
    currentView==="warnings"?renderWarnings():currentView==="hosts"?renderHosts():currentView==="containers"?renderContainers():currentView==="processes"?renderProcesses():currentView==="nodes"?renderNodes(rows):currentView==="topology"?renderTopology(rows):currentView==="nodegraph"?renderNodeGraph(rows):currentView==="processmap"||currentView==="containermap"?renderEntityMap(rows):!rows.length?empty("No matching endpoints",""):
    currentView==="topics"?renderTopics(rows):currentView==="endpoints"?renderEndpoints(rows):currentView==="pubs"?renderEndpoints(rows.filter(r=>r.side==="pub")):currentView==="subs"?renderEndpoints(rows.filter(r=>r.side==="recv")):renderGraph(rows);
  if($("#content").firstChild!==content)$("#content").replaceChildren(content);
}
async function loadState() {
  try {
    const url=stateUrl(),response=await fetch(url,{cache:"no-store"});if(!response.ok)throw Error(`HTTP ${response.status}`);
    const next=await response.json();if(url!==stateUrl())return;state=next;const current=$("#domain").value;
    const domains=[...new Set(state.endpoints.map(r=>domainLabel(r.domain_id)))].sort();
    const signature=JSON.stringify(domains),selector=$("#domain");
    if(selector.dataset.options!==signature){const any=element("option","All domains");any.value="";selector.replaceChildren(any);domains.forEach(d=>{const e=element("option",d==="?"?"Unknown domain":`Domain ${d}`);e.value=d;selector.append(e);});selector.dataset.options=signature;selector.value=domains.includes(current)?current:"";}
    $("#connection").className="connection";$("#connection span:last-child").textContent="Live connection";
    render();
  } catch(error) {$("#connection").className="connection offline";$("#connection span:last-child").textContent="Reconnecting";}
}
async function refresh(){await loadState();setTimeout(refresh,2000);}
document.querySelectorAll("[data-view]").forEach(e=>e.addEventListener("click",()=>navigate({view:e.dataset.view})));
$("#search").addEventListener("input",render);$("#domain").addEventListener("change",render);
$("#issues-only").addEventListener("change",()=>{viewBoxes.clear();render();});
$("#ignore-stale").addEventListener("change",()=>{viewBoxes.clear();render();});
$("#hide-zero-hz").addEventListener("change",()=>{viewBoxes.clear();render();});
$("#hide-empty-processes").addEventListener("change",()=>{viewBoxes.clear();render();});
$("#running-only").addEventListener("change",()=>{viewBoxes.clear();render();});
function changeThresholds(){warningPercent=Math.max(0,Math.min(99,Number($("#warning-threshold").value)||0));errorPercent=Math.max(warningPercent+1,Math.min(100,Number($("#error-threshold").value)||30));$("#warning-threshold").value=String(warningPercent);$("#error-threshold").value=String(errorPercent);loadState();}
$("#warning-threshold").addEventListener("change",changeThresholds);$("#error-threshold").addEventListener("change",changeThresholds);
$("#all-hosts").addEventListener("click",()=>navigate({view:"hosts",host:""}));
$("#open-topology").addEventListener("click",()=>navigate({view:"topology"}));
$("#open-expected-rates").addEventListener("click",()=>navigate({view:"expected-rates"}));
$("#reset").addEventListener("click",()=>removeData("/api/v1/state"));
function closeMap(){if(history.state?.from)history.back();else navigate({view:"topics"});}
$("#close-map").addEventListener("click",closeMap);
addEventListener("keydown",event=>{if(event.key==="Escape"&&mapViews.includes(currentView))closeMap();});
addEventListener("popstate",event=>restoreRoute(event.state||{}));
$("#export").addEventListener("click",()=>{const url=URL.createObjectURL(new Blob([JSON.stringify(state,null,2)],{type:"application/json"}));const a=element("a");a.href=url;a.download="pulse-snapshot.json";a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);});
if(history.state)restoreRoute(history.state);else{history.replaceState(routeState(),"","#"+currentView);render();}refresh();
