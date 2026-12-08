"use strict";
globalThis.PulseGraphs = {
  languages:{python:{label:'py',color:'#73a7ff',fill:'#193a57'},cpp:{label:'c++',color:'#70cbaa',fill:'#174238'},mixed:{label:'mixed',color:'#c39bff',fill:'#3b2b53'}},
  languageSuffix(language){return this.languages[language]?' · '+this.languages[language].label:'';},
  languageStyle(language){const info=this.languages[language];return info?`,style="rounded,filled",fillcolor="${info.fill}",color="${info.color}"`:'';},
  defaults: [
    'digraph pulse { graph [rankdir=LR,bgcolor="transparent",pad=.35,nodesep=.35,ranksep=1.1,fontname="sans-serif",fontsize=11,fontcolor="#e6edf7"];',
    'node [shape=box,style="rounded,filled",fillcolor="#17263e",color="#405b82",fontcolor="#e6edf7",fontname="sans-serif",fontsize=11,margin=".16,.11"];',
    'edge [arrowsize=.6,penwidth=1.5,fontname="sans-serif",fontsize=10];'
  ],
  issueStyle(level) {
    const color=level==='error'?'#ed9187':level==='warning'?'#eab96d':null;
    return color?`,color="${color}",fontcolor="${color}",penwidth=2`:'';
  },
  topology(hosts,rows,expansion,connections=false,showDomains=true,grouping={},health={}) {
    const q=JSON.stringify,lines=this.defaults.slice(),actions={},owners=new Map();let serial=0;
    lines.push('edge [color="#edf2fa",fillcolor="#edf2fa"];');
    if(!connections)lines.push('graph [pack=true,packmode="array_u2"];');
    const rowKey=r=>JSON.stringify([r.source_id,r.side,r.id]);
    const group=(key,label,count,visible,level,scope,children,language)=>{
      if(!visible)return children();
      const id=`v${serial++}`,open=expansion.has(key)?expansion.get(key):true;
      actions[id]={expand:key,open:!open};
      if(level)Object.assign(actions[id],{warningScope:scope,severity:level});
      label+=this.languageSuffix(language);
      if(!open){lines.push(`${id} [id=${q(id)},label=${q('+ '+label+'\n'+count)}${this.languageStyle(language)}${this.issueStyle(level)}];`);return id;}
      lines.push(`subgraph cluster_${id} { graph [id=${q(id)},label=${q('− '+label)},labelloc=t,labeljust=l,style=rounded,color="#3c577e",fontcolor="#e6edf7",penwidth=1,margin=14,packmode="array_u2"${this.languageStyle(language)}${this.issueStyle(level)}];`);
      let first=children();if(!first){first=`v${serial++}`;lines.push(`${first} [label=${q(count)}];`);}lines.push('}');return first;
    };
    for(const host of hosts){
      const hostOwner=group(`host/${host.host_id}`,host.host_id,`${host.snapshot.containers.length} containers`,grouping.host!==false,health.hosts?.get(host.host_id),{host:host.host_id,label:host.host_id},()=>{
        let first;
        for(const c of host.snapshot.containers){
          const owner=group(`container/${host.host_id}/${c.id}`,c.name,`${c.processes.length} processes`,grouping.container!==false,health.containers?.get(q([host.host_id,c.id])),{host:host.host_id,container_id:c.id,label:c.name},()=>{
            let firstProcess;
            for(const p of c.processes){
              const processRows=rows.filter(r=>r.source_id===p.source_id),names=[...new Set([...(p.window.nodes||[]),...p.window.endpoints.map(e=>e.node).filter(Boolean)])];
              const processOwner=group(`process/${p.source_id}`,'PID '+p.pid+(showDomains?' · D'+(p.window.domain_id??'?'):''),`${names.length} nodes`,grouping.process!==false,health.processes?.get(p.source_id),{host:host.host_id,container_id:c.id,source_id:p.source_id,label:'PID '+p.pid},()=>{
                let firstNode;
                for(const name of names){
                  const id=`v${serial++}`,owned=processRows.filter(r=>r.node===name),level=health.nodes?.get(q([p.source_id,name]));
                  lines.push(`${id} [id=${q(id)},label=${q(name+this.languageSuffix(p.language))}${this.languageStyle(p.language)}${this.issueStyle(level)}];`);
                  actions[id]={view:level?'warnings':'nodegraph',source_id:p.source_id,node:name};
                  if(level)actions[id].warningScope={host:host.host_id,container_id:c.id,source_id:p.source_id,node:name,domain_id:p.window.domain_id??null,label:name};
                  for(const r of owned)owners.set(rowKey(r),id);firstNode=firstNode||id;
                }return firstNode;
              },p.language);
              for(const r of processRows)if(!owners.has(rowKey(r)))owners.set(rowKey(r),processOwner);firstProcess=firstProcess||processOwner;
            }return firstProcess;
          });
          for(const r of rows.filter(r=>r.host===host.host_id&&r.container_id===c.id))if(!owners.has(rowKey(r)))owners.set(rowKey(r),owner);first=first||owner;
        }return first;
      });
      for(const r of rows.filter(r=>r.host===host.host_id))if(!owners.has(rowKey(r)))owners.set(rowKey(r),hostOwner);
    }
    if(connections){
      const topics=new Map(),edges=new Set();
      for(const row of rows){const owner=owners.get(rowKey(row));if(!owner)continue;const key=JSON.stringify([row.domain_id,row.topic,row.domain_id===null?row.source_id:null]);if(!topics.has(key))topics.set(key,{pub:new Set(),recv:new Set()});topics.get(key)[row.side].add(owner);}
      edges:for(const topic of topics.values())for(const pub of topic.pub)for(const sub of topic.recv){if(pub!==sub)edges.add(`${pub} -> ${sub};`);if(edges.size>=2500)break edges;}
      lines.push(...edges);
    }
    lines.push('}');return {dot:lines.join('\n'),actions,engine:connections?'dot':'osage'};
  },
  paths(row) {
    const active=[['inter',row.inter_hz,'#73a7ff'],['intra',row.intra_hz,'#c39bff']].filter(p=>p[1]>0);
    return active.length?active:[['unknown',0,'#8292ad']];
  },
  connect(lines,from,to,row) {
    const q=JSON.stringify;
    for(const [path,rate,color] of this.paths(row)){
      const label=row.status==='live'?`${rate.toFixed(2)} Hz`:'stale';
      lines.push(`${from} -> ${to} [color=${q(color)},fillcolor=${q(color)},fontcolor=${q(color)},label=${q(label)},tooltip=${q(`${row.node||'Unknown owner'} · ${row.side} #${row.id} · ${path}`)}${row.status!=='live'?',style=dashed':''}];`);
    }
  },
  endpointNode(id,name,rows,attributes='') {
    const q=JSON.stringify,key=row=>JSON.stringify([row.source_id,row.side,row.id]),groups=new Map(),endpoints=new Map();
    for(const row of rows){
      const group=JSON.stringify([row.side,row.domain_id,row.topic]);
      if(!groups.has(group))groups.set(group,new Set());
      groups.get(group).add(key(row));endpoints.set(key(row),row);
    }
    if(![...groups.values()].some(group=>group.size>1))return {dot:`${id} [id=${q(id)},label=${q(name)}${attributes}];`,anchor:()=>id};
    const escape=value=>String(value).replace(/[&<>"']/g,char=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
    const ports=new Map([...endpoints.keys()].map((key,index)=>[key,`endpoint_${index}`]));
    const subscriptions=[...endpoints.values()].filter(row=>row.side==='recv'),publishers=[...endpoints.values()].filter(row=>row.side==='pub');
    const cell=row=>row?`<TD PORT="${ports.get(key(row))}" BORDER="1" COLOR="#405b82" BGCOLOR="#152136">${row.side==='recv'?'Sub':'Pub'} #${escape(row.id)}</TD>`:'<TD BORDER="0"></TD>';
    const label=['<TABLE BORDER="0" CELLBORDER="0" CELLSPACING="4" CELLPADDING="5">',`<TR><TD COLSPAN="2">${escape(name)}</TD></TR>`];
    for(let i=0;i<Math.max(subscriptions.length,publishers.length);i++)label.push(`<TR>${cell(subscriptions[i])}${cell(publishers[i])}</TR>`);
    label.push('</TABLE>');
    return {dot:`${id} [id=${q(id)},label=<${label.join('')}>${attributes}];`,anchor:row=>`${id}:${ports.get(key(row))}:${row.side==='recv'?'w':'e'}`};
  },
  topic(rows,topic,domain,grouping={}) {
    const q=JSON.stringify,lines=this.defaults.slice(),actions={},edges=[];let serial=0;
    lines.push(`topic [label=${q(topic)},fillcolor="#203b64",color="#6090d0"];`);
    for(const side of ['pub','recv']){
      const selected=rows.filter(r=>r.side===side),hosts=[...new Set(selected.map(r=>r.host))];
      for(const host of hosts){
        if(grouping.host!==false)lines.push(`subgraph cluster_${serial++} { graph [label=${q(host)},style=rounded,color="#46638a",margin=16];`);
        const containers=[...new Set(selected.filter(r=>r.host===host).map(r=>r.container_id))];
        for(const cid of containers){
          const endpoints=selected.filter(r=>r.host===host&&r.container_id===cid);
          if(grouping.container!==false)lines.push(`subgraph cluster_${serial++} { graph [label=${q(endpoints[0].container)},style=rounded,color="#2c405e",margin=12];`);
          for(const source of [...new Set(endpoints.map(r=>r.source_id))]){
            const group=endpoints.filter(r=>r.source_id===source),processId=`process_${serial++}`;
            if(grouping.process!==false){
              lines.push(`subgraph cluster_${serial++} { graph [id=${q(processId)},label=${q('PID '+group[0].pid+this.languageSuffix(group[0].language))},style=rounded,color="#253957",margin=10${this.languageStyle(group[0].language)}];`);
              actions[processId]={view:'processmap',host,container_id:cid,source_id:source};
            }
            for(const row of group){
              const id=`endpoint_${serial++}`;
              lines.push(`${id} [id=${q(id)},label=${q((row.node||'Unknown owner')+'\n#'+row.id+this.languageSuffix(row.language))}${this.languageStyle(row.language)}];`);
              if(row.node)actions[id]={view:'nodegraph',host,source_id:row.source_id,node:row.node};
              this.connect(edges,side==='pub'?id:'topic',side==='pub'?'topic':id,row);
            }
            if(grouping.process!==false)lines.push('}');
          }
          if(grouping.container!==false)lines.push('}');
        }
        if(grouping.host!==false)lines.push('}');
      }
    }
    lines.push(...edges,'}');return {dot:lines.join('\n'),actions};
  },
  node(rows,identity,grouping={}) {
    const q=JSON.stringify,lines=this.defaults.slice(),actions={};let serial=0;const topics=new Map();
    if(grouping.host!==false)lines.push(`subgraph cluster_node_host { graph [label=${q(identity.host)},style=rounded,color="#46638a",margin=16];`);
    if(grouping.container!==false){
      lines.push(`subgraph cluster_node_container { graph [id="node_container",label=${q(identity.container)},style=rounded,color="#2c405e",margin=12];`);
      actions.node_container={view:'containermap',host:identity.host,container_id:identity.container_id};
    }
    if(grouping.process!==false){
      lines.push(`subgraph cluster_node_process { graph [id="node_process",label=${q('PID '+identity.pid+this.languageSuffix(identity.language))},style=rounded,color="#253957",margin=10${this.languageStyle(identity.language)}];`);
      actions.node_process={view:'processmap',host:identity.host,container_id:identity.container_id,source_id:identity.source_id};
    }
    const center=this.endpointNode('center',identity.node+this.languageSuffix(identity.language),rows,',fillcolor="#203b64",color="#6090d0"'+this.languageStyle(identity.language));
    lines.push(center.dot);
    for(const level of ['process','container','host'])if(grouping[level]!==false)lines.push('}');
    for(const row of rows){
      const key=JSON.stringify([row.side,row.domain_id,row.topic]);
      if(!topics.has(key)){const id=`topic_${serial++}`;topics.set(key,id);lines.push(`${id} [id=${q(id)},label=${q(row.topic)}];`);actions[id]={view:'graph',topic:row.topic,domain_id:row.domain_id,scope:row.domain_id===null?row.source_id:null};}
      this.connect(lines,row.side==='recv'?topics.get(key):center.anchor(row),row.side==='recv'?center.anchor(row):topics.get(key),row);
    }
    lines.push('}');return {dot:lines.join('\n'),actions};
  },
  entity(rows,identity,processes,showDomains=true,grouping={}) {
    const q=JSON.stringify,lines=this.defaults.slice(),actions={},owners=new Map(),edges=[],topics=new Map();let serial=0;
    if(grouping.host!==false)lines.push(`subgraph cluster_entity_host { graph [label=${q(identity.host)},style=rounded,color="#46638a",margin=16];`);
    if(grouping.container!==false){
      lines.push(`subgraph cluster_entity_container { graph [id="entity_container",label=${q(identity.container)},style=rounded,color="#2c405e",margin=12];`);
      actions.entity_container={view:'containermap',host:identity.host,container_id:identity.container_id};
    }
    for(const process of processes){
      const cluster=`process_${serial++}`;
      if(grouping.process!==false){
        lines.push(`subgraph cluster_${cluster} { graph [id=${q(cluster)},label=${q('PID '+process.pid+(showDomains?' · D'+(process.window.domain_id??'?'):'')+this.languageSuffix(process.language))},style=rounded,color="#253957",margin=10${this.languageStyle(process.language)}];`);
        actions[cluster]={view:'processmap',host:identity.host,container_id:identity.container_id,source_id:process.source_id};
      }
      const names=[...new Set([...(process.window.nodes||[]),...process.window.endpoints.map(e=>e.node).filter(Boolean)])];
      if(!names.length)lines.push(`empty_${serial++} [label="No observed nodes"];`);
      for(const name of names){
        const id=`node_${serial++}`,nodeRows=rows.filter(row=>row.source_id===process.source_id&&row.node===name),node=this.endpointNode(id,name+this.languageSuffix(process.language),nodeRows,this.languageStyle(process.language));
        lines.push(node.dot);owners.set(JSON.stringify([process.source_id,name]),node);actions[id]={view:'nodegraph',host:identity.host,source_id:process.source_id,node:name};
      }
      if(grouping.process!==false)lines.push('}');
    }
    if(grouping.container!==false)lines.push('}');
    if(grouping.host!==false)lines.push('}');
    for(const row of rows){
      const node=owners.get(JSON.stringify([row.source_id,row.node]));if(!node)continue;
      const owner=node.anchor(row);
      const key=JSON.stringify([row.side,row.domain_id,row.topic,row.domain_id===null?row.source_id:null]);
      if(!topics.has(key)){const id=`topic_${serial++}`;topics.set(key,id);lines.push(`${id} [id=${q(id)},label=${q(row.topic)}];`);actions[id]={view:'graph',topic:row.topic,domain_id:row.domain_id,scope:row.domain_id===null?row.source_id:null};}
      this.connect(edges,row.side==='recv'?topics.get(key):owner,row.side==='recv'?owner:topics.get(key),row);
    }
    lines.push(...edges,'}');return {dot:lines.join('\n'),actions};
  }
};
