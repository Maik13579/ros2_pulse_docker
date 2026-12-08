"use strict";
const assert=require("node:assert/strict");
globalThis.crypto??=require('node:crypto').webcrypto;
require("../pulse_web/static/graphs.js");
const Viz=require("../pulse_web/static/viz-global.js");
const rows=[
  {host:"host-a",container:"pubs",container_id:"a",pid:15,source_id:"a/15",node:"/talker",topic:"/scan",domain_id:42,side:"pub",id:1,inter_hz:20,intra_hz:20,status:"live"},
  {host:"host-b",container:"subs",container_id:"b",pid:15,source_id:"b/15",node:"/listener",topic:"/scan",domain_id:42,side:"recv",id:2,inter_hz:20,intra_hz:0,status:"live"},
  {host:"host-a",container:"pubs",container_id:"a",pid:15,source_id:"a/15",node:"/intra_listener",topic:"/scan",domain_id:42,side:"recv",id:3,inter_hz:0,intra_hz:20,status:"live"}
];
const hosts=["a","b"].map((id,i)=>({host_id:`host-${id}`,snapshot:{containers:[{id,name:i?"subs":"pubs",processes:[{pid:15,source_id:`${id}/15`,window:{domain_id:42,endpoints:rows.filter(r=>r.container_id===id)}}]}]}}));
(async()=>{
  const viz=await Viz.instance();
  const topic=PulseGraphs.topic(rows,"/scan",42);
  const decode=s=>s.replace(/&#(\d+);/g,(_,n)=>String.fromCodePoint(Number(n)));
  const svg=decode(viz.renderString(topic.dot,{format:"svg"}));
  assert(svg.includes('host-a')&&svg.includes('host-b')&&svg.includes('pubs')&&svg.includes('subs'));
  assert(svg.includes('#73a7ff')&&svg.includes('#c39bff'));
  assert(Object.values(topic.actions).some(a=>a.view==='nodegraph'));
  assert(Object.values(topic.actions).some(a=>a.view==='processmap'));
  const topicLayout=viz.renderJSON(topic.dot),center=topicLayout.objects.find(o=>o.name==='topic');
  assert(topicLayout.objects.filter(o=>o.nodes).every(o=>!o.nodes.includes(center._gvid)),'topic must remain outside host/container clusters');
  const node=PulseGraphs.node(rows.filter(r=>r.node==='/talker'),rows[0]);
  assert(Object.values(node.actions).some(a=>a.view==='graph'&&a.topic==='/scan'));
  assert(node.actions.node_process.view==='processmap');
  assert(node.actions.node_container.view==='containermap');
  assert(viz.renderString(node.dot,{format:'svg'}).includes('/talker'));
  const nodeLayout=viz.renderJSON(node.dot),central=nodeLayout.objects.find(o=>o.name==='center');
  assert.equal(nodeLayout.objects.filter(o=>o.nodes&&o.nodes.includes(central._gvid)).length,3);
  assert(nodeLayout.objects.filter(o=>o.nodes).every(o=>!o.nodes.includes(nodeLayout.objects.find(n=>n.name==='topic_0')._gvid)));
  assert(!node.dot.includes('<TABLE'),'one endpoint using two transports does not need separate endpoint slots');
  for(const template of [rows[0],rows[1]]){
    const repeated=[3,4].map(id=>({...template,id})),model=PulseGraphs.node(repeated,template),layout=viz.renderJSON(model.dot);
    const role=template.side==='pub'?'Pub':'Sub',port=template.side==='pub'?'tailport':'headport';
    assert(layout.objects.find(o=>o.name==='center').label.includes(`${role} #3`));
    assert.equal(new Set(layout.edges.map(edge=>edge[port])).size,2,'each endpoint has a distinct arrow attachment');
    assert(layout.edges.every(edge=>edge[port]?.endsWith(template.side==='pub'?':e':':w')));
    assert(decode(viz.renderString(model.dot,{format:'svg'})).includes(`${role} #4`));
    const process={pid:template.pid,source_id:template.source_id,window:{domain_id:42,endpoints:repeated}};
    const entityLayout=viz.renderJSON(PulseGraphs.entity(repeated,template,[process]).dot);
    assert.equal(new Set(entityLayout.edges.map(edge=>edge[port])).size,2,'PID and container maps use the same endpoint slots');
  }
  const separateTopics=PulseGraphs.node([rows[1],{...rows[1],id:4,topic:'/other'}],rows[1]);
  assert(!separateTopics.dot.includes('<TABLE'),'different topics already distinguish the arrows');
  const mixed=PulseGraphs.node(['pub','recv'].flatMap(side=>[3,4].map(id=>({...rows[1],side,id}))),rows[1]);
  const mixedJSON=viz.renderJSON(mixed.dot);
  assert.equal(new Set(mixedJSON.edges.map(edge=>edge.headport||edge.tailport)).size,4,'publisher and subscription IDs have separate slots');
  const topology=PulseGraphs.topology(hosts,rows,new Map());
  assert(!topology.dot.includes('/scan'));
  assert(topology.dot.includes('/talker')&&topology.dot.includes('/listener'),'topology starts fully expanded');
  const collapsed=PulseGraphs.topology(hosts,rows,new Map([['container/host-a/a',false]]));
  assert(!collapsed.dot.includes('/talker')&&collapsed.dot.includes('/listener'),'manual collapse overrides the default');
  assert(decode(viz.renderString(topology.dot,{format:'svg'})).includes('host-a'));
  const expanded=PulseGraphs.topology(hosts,rows,new Map([['container/host-a/a',true]]));
  assert(expanded.dot.includes('PID 15'));
  assert(viz.renderString(expanded.dot,{format:'svg'}).includes('PID 15'));
  const nodes=PulseGraphs.topology(hosts,rows,new Map([['container/host-a/a',true],['process/a/15',true]]));
  assert(Object.values(nodes.actions).some(a=>a.view==='nodegraph'&&a.node==='/talker'));
  assert(viz.renderString(nodes.dot,{format:'svg'}).includes('/talker'));
  assert(!PulseGraphs.topology(hosts,rows,new Map(),false).dot.includes(' -> '));
  assert(viz.renderString(PulseGraphs.topology(hosts,rows,new Map(),true).dot,{format:'svg'}).includes('#edf2fa'));
  assert.equal(topology.engine,'osage');
  assert(viz.renderString(topology.dot,{format:'svg',engine:topology.engine}).includes('<svg'));
  const entity=PulseGraphs.entity(rows.filter(r=>r.container_id==='a'),{host:'host-a',container:'pubs',container_id:'a'},hosts[0].snapshot.containers[0].processes);
  assert(viz.renderString(entity.dot,{format:'svg'}).includes('/talker'));
  assert(Object.values(entity.actions).some(a=>a.view==='nodegraph'));
  assert(Object.values(entity.actions).some(a=>a.view==='processmap'));
  assert.equal(entity.actions.entity_container.view,'containermap');
  const entityJSON=viz.renderJSON(entity.dot),entityGroups=entityJSON.objects.filter(o=>o.nodes);
  assert.equal(entityGroups.length,3,'PID map groups nodes inside host, container and shared PID boxes');
  assert.equal(entityJSON.objects.find(o=>o.name==='cluster_entity_host').label,'host-a');
  assert.equal(entityJSON.objects.find(o=>o.name==='cluster_entity_container').label,'pubs');
  for(const node of entityJSON.objects.filter(o=>o.name.startsWith('node_')))assert(entityGroups.every(group=>group.nodes.includes(node._gvid)));
  assert(entityJSON.objects.filter(o=>o.name.startsWith('topic_')).every(o=>entityGroups.every(group=>!group.nodes.includes(o._gvid))));
  for(let mask=0;mask<8;mask++){
    const grouping={host:Boolean(mask&1),container:Boolean(mask&2),process:Boolean(mask&4)};
    const models=[PulseGraphs.topic(rows,'/scan',42,grouping),PulseGraphs.node([rows[0]],rows[0],grouping),
      PulseGraphs.entity(rows.filter(r=>r.container_id==='a'),rows[0],hosts[0].snapshot.containers[0].processes,true,grouping),
      PulseGraphs.topology(hosts,rows,new Map(),false,true,grouping)];
    for(const model of models){
      const layout=viz.renderJSON(model.dot,{engine:model.engine||'dot'});
      assert(model.dot.includes('/talker'),'hiding boxes preserves their nodes');
      if(mask===0)assert(!layout.objects.some(object=>object.nodes),'all grouping boxes can be hidden');
      if(!grouping.host)assert(!model.dot.includes('label="host-a"')&&!model.dot.includes('label="− host-a"'));
      if(!grouping.container)assert(!model.dot.includes('label="pubs"')&&!model.dot.includes('label="− pubs"'));
      if(!grouping.process)assert(!model.dot.includes('PID 15'));
    }
  }
  const hiddenCollapsed=PulseGraphs.topology(hosts,rows,new Map([['host/host-a',false]]),false,true,{host:false});
  assert(hiddenCollapsed.dot.includes('/talker'),'hidden collapsed boxes still expose their children');
  const health={hosts:new Map([['host-a','error'],['host-b','warning']]),containers:new Map([[JSON.stringify(['host-a','a']),'error']]),
    processes:new Map([['a/15','error']]),nodes:new Map([[JSON.stringify(['a/15','/talker']),'error']])};
  const colored=viz.renderJSON(PulseGraphs.topology(hosts,rows,new Map(),false,true,{},health).dot,{engine:'osage'});
  for(const label of ['− host-a','− pubs','− PID 15 · D42','/talker'])assert(colored.objects.some(object=>object.label===label&&object.color==='#ed9187'),'affected hierarchy stays red');
  assert(colored.objects.some(object=>object.label==='− host-b'&&object.color==='#eab96d'));
  const collapsedIssue=viz.renderJSON(PulseGraphs.topology(hosts,rows,new Map([['host/host-a',false]]),false,true,{},health).dot,{engine:'osage'});
  assert(collapsedIssue.objects.some(object=>object.label?.startsWith('+ host-a')&&object.color==='#ed9187'),'collapsed groups retain severity');
  const parentOnly=viz.renderJSON(PulseGraphs.topology(hosts,rows,new Map(),false,true,{}, {hosts:new Map([['host-a','warning']])}).dot,{engine:'osage'});
  const healthyContainer=parentOnly.objects.find(object=>object.label==='− pubs');
  assert.equal(healthyContainer.color,'#3c577e');
  assert.equal(healthyContainer.fontcolor,'#e6edf7','healthy children must not inherit a parent warning color');
  assert.equal(Number(healthyContainer.penwidth),1);
  const alertActions=Object.values(PulseGraphs.topology(hosts,rows,new Map(),false,true,{},health).actions);
  assert(alertActions.some(action=>action.view==='warnings'&&action.warningScope.node==='/talker'));
  assert(alertActions.some(action=>action.expand==='host/host-a'&&action.warningScope.host==='host-a'),'group warnings keep a separate expansion action');
  assert(alertActions.some(action=>action.expand==='process/a/15'&&action.warningScope.source_id==='a/15'));
  for(const [language,info] of Object.entries(PulseGraphs.languages)){
    const typedRows=rows.map(row=>({...row,language})),typedHosts=JSON.parse(JSON.stringify(hosts));
    for(const host of typedHosts)for(const container of host.snapshot.containers)for(const process of container.processes)process.language=language;
    const models=[PulseGraphs.topic(typedRows,'/scan',42),PulseGraphs.node([typedRows[0]],typedRows[0]),PulseGraphs.entity(typedRows.filter(row=>row.container_id==='a'),typedRows[0],typedHosts[0].snapshot.containers[0].processes),PulseGraphs.topology(typedHosts,typedRows,new Map())];
    for(const model of models){
      const layout=viz.renderJSON(model.dot,{engine:model.engine||'dot'});
      assert(layout.objects.some(object=>object.label?.includes(info.label)&&object.fillcolor===info.fill&&object.color===info.color),'process/node colors and labels reflect the detected client libraries');
      for(const edge of layout.edges||[])assert(['#73a7ff','#c39bff','#8292ad'].includes(edge.color),'language coloring must not change transport edges');
    }
    const alert=viz.renderJSON(PulseGraphs.topology(typedHosts,typedRows,new Map(),false,true,{},health).dot,{engine:'osage'});
    assert(alert.objects.some(object=>object.label?.startsWith('/talker')&&object.color==='#ed9187'&&object.fillcolor===info.fill),'warnings retain their severity outline and the language fill');
    const collapsed=viz.renderJSON(PulseGraphs.topology(typedHosts,typedRows,new Map([['process/a/15',false]])).dot,{engine:'osage'});
    assert(collapsed.objects.some(object=>object.label?.includes('+ PID 15')&&object.label.includes(info.label)&&object.fillcolor===info.fill),'collapsed process boxes retain their language');
  }
  console.log('Graph languages: py/c++/mixed colors, severity precedence and transport colors passed');
  console.log('Graphviz: grouping, compact packing, domain/transport display, expansion and map navigation passed');
})().catch(error=>{console.error(error);process.exitCode=1;});
