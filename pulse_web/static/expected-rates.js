"use strict";
const ExpectedRates=(()=>{
  let draft=null,dirty=false,saving=false,message='',cached=null,signature='',updates=[];
  const expanded=new Map();
  const copy=value=>JSON.parse(JSON.stringify(value));
  function sync(){
    const saved=state.expected_rates;
    if(!draft||(saved&&!dirty&&saved.revision!==draft.revision)){
      draft=copy(saved||{version:1,topics:{},revision:''});cached=null;
    }
  }
  function changed(structural=false){dirty=true;message='';if(structural)cached=null;actions();}
  function input(value,label,change){
    const field=element('input',undefined,'rate-input');field.type='text';field.value=value||'';
    field.placeholder='—';field.setAttribute('aria-label',label);field.title='Hz: 20 or 10-15';
    field.addEventListener('input',()=>{change(field.value);changed();});return field;
  }
  function button(text,label,click){const b=element('button',text,'subtle');b.title=label;b.setAttribute('aria-label',label);b.addEventListener('click',click);return b;}
  function actions(){
    const target=$('#expected-actions');
    if(currentView!=='expected-rates'){target.replaceChildren();return;}
    sync();const note=element('span',message||(dirty?'Unsaved changes':''),message?'rate-message':'muted');
    const reload=button('Reload','Reload saved expected rates',()=>{draft=copy(state.expected_rates);dirty=false;message='';cached=null;render();});
    const save=button(saving?'Saving…':'Save','Save expected rates',saveDraft);save.dataset.saveRates='true';save.disabled=saving||!dirty;
    target.replaceChildren(note,...(dirty?[reload]:[]),save);
  }
  async function saveDraft(){
    if(saving||!dirty)return;saving=true;actions();
    try{
      const sent=JSON.stringify(draft);
      const body=copy(draft);
      for(const settings of Object.values(body.topics)){
        settings.expected_rate=settings.expected_rate?.trim()||null;
        for(const side of ['pub','sub'])for(const [node,rate] of Object.entries(settings[side])){
          if(!rate.trim())throw Error(`${node}: enter an expected rate or remove the rule`);
          settings[side][node]=rate.trim();
        }
      }
      const response=await fetch('/api/v1/expected-rates',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
      const saved=await response.json();if(!response.ok)throw Error(saved.error||'Could not save expected rates');
      // Keep edits made while the save request was in flight.
      const edited=JSON.stringify(draft)!==sent;
      if(!edited){draft=copy(saved);dirty=false;cached=null;}
      else draft.revision=saved.revision;
      state.expected_rates=saved;message=edited?'Saved; newer edits are unsaved':'Saved';render();await loadState();
    }catch(error){message=error.message;}
    finally{saving=false;actions();}
  }
  function rows(topic,node,side){
    const domain=$('#domain').value;
    return shownEndpoints().filter(row=>row.topic===topic&&(!node||row.node===node)&&row.side===side&&(!domain||domainLabel(row.domain_id)===domain));
  }
  function issues(topic,node,side){
    const domain=$('#domain').value;
    return (state.warnings||[]).filter(issue=>!issue.ignored&&topicVisible(issue)&&issue.topic===topic&&(!domain||domainLabel(issue.domain_id)===domain)&&
      (!node||(issue.node===node&&issue.side===side))&&(!ignoreStale()||issue.kind!=='source_stale'));
  }
  function issueLines(topic){
    const panel=element('div',undefined,'rate-issues');
    panel.setAttribute('aria-label','Warnings for '+topic);
    updates.push(()=>{
      const active=issues(topic);panel.hidden=!active.length;
      panel.replaceChildren(...active.map(issue=>{
        const line=element('button',undefined,'rate-issue rate-'+issue.severity);line.type='button';line.dataset.rateIssue=issue.key;
        const endpoint=issue.node?`${issue.side==='recv'?'Sub':'Pub'} ${issue.node} #${issue.id}`:'Topic';
        const location=[issue.host,issue.container,issue.pid===undefined?'':`PID ${issue.pid}`].filter(Boolean).join(' / ');
        const domain=$('#domain').value?'':` · D${domainLabel(issue.domain_id)}`;
        line.append(issuePill(issue.severity),element('span',endpoint+domain,'rate-issue-name'),
          element('span',`${hz(issue.received_hz)} / ${issue.expected_rate||hz(issue.expected_hz)} Hz`,'rate-issue-value'),element('span',issue.message));
        line.title=[location,'View this warning'].filter(Boolean).join(' · ');
        line.addEventListener('click',()=>navigate({view:'warnings',warningScope:{topic,key:issue.key,label:issue.node||topic}}));
        return line;
      }));
    });
    return panel;
  }
  function liveRate(target,topic,node,side){
    const all=rows(topic,node,side),live=all.filter(row=>row.status==='live'&&!row.partial),groups=new Map();
    for(const row of live){const key=row.domain_id===null?'? / '+row.source_id:domainLabel(row.domain_id);if(!groups.has(key))groups.set(key,[]);groups.get(key).push(row);}
    const values=[];
    for(const [domain,endpoints] of groups){
      const rates=endpoints.map(endpointHz),min=Math.min(...rates),max=Math.max(...rates);
      const rate=node?(min===max?hz(min):`${hz(min)} – ${hz(max)}`):hz(rates.reduce((a,b)=>a+b,0));
      const text=element('div',`${rate} Hz${$('#domain').value?'':` · D${domain}`}`);
      values.push(text);
    }
    if(!values.length)values.push(element('div','0.00 Hz'),element('span',all.some(row=>row.status==='live')?'PARTIAL':all.length?'STALE':'MISSING','rate-presence muted'));
    target.replaceChildren(...values);target.title=live.map(row=>`${row.side==='pub'?'Pub':'Sub'} #${row.id}: ${hz(endpointHz(row))} Hz · ${row.host} / ${row.container} / PID ${row.pid}`).join('\n');
    if(node&&live.length>1){
      const details=element('details',undefined,'rate-endpoints'),summary=element('summary',`${live.length} endpoints`),key=JSON.stringify([topic,node,side]);details.open=expanded.get(key)||false;
      summary.addEventListener('click',event=>{event.preventDefault();details.open=!details.open;expanded.set(key,details.open);});details.append(summary);
      for(const row of live)details.append(element('div',`#${row.id} · ${hz(endpointHz(row))} Hz · ${row.host} / ${row.container} / PID ${row.pid}`));
      target.append(details);
    }
    return worst(...issues(topic,node,side).map(issue=>issue.severity));
  }
  function autocomplete(field,names,id){
    field.setAttribute('list',id);const list=element('datalist');list.id=id;
    for(const name of names){const option=element('option');option.value=name;list.append(option);}return list;
  }
  function addForm(parent,label,names,onAdd,rateRequired=false){
    const form=element('form',undefined,'rate-add'),name=element('input'),expected=element('input'),submit=element('button','+','subtle');
    name.type='text';name.placeholder=label;name.required=true;name.setAttribute('aria-label',label);
    expected.type='text';expected.className='rate-input';expected.placeholder='Expected Hz';expected.required=rateRequired;expected.setAttribute('aria-label',label+' expected Hz');
    const list=autocomplete(name,names,'rate-options-'+(++addForm.sequence));submit.type='submit';submit.setAttribute('aria-label','Add '+label.toLowerCase());
    form.append(name,expected,submit,list);
    form.addEventListener('submit',event=>{event.preventDefault();const value=name.value.trim();if(!value.startsWith('/')||/\s/.test(value)){name.setCustomValidity('Use a name starting with /, without whitespace');name.reportValidity();return;}name.setCustomValidity('');if(rateRequired&&!expected.value.trim())return;onAdd(value,expected.value.trim());});
    name.addEventListener('input',()=>name.setCustomValidity(''));parent.append(form);
  }
  addForm.sequence=0;
  function sidePanel(topic,settings,side){
    const panel=element('section',undefined,'rate-side');panel.append(element('h2',side==='pub'?'Publishers':'Subscribers'));
    const head=element('div',undefined,'rate-rule rate-labels');head.append(element('span','NODE'),element('span','CURRENT Hz'),element('span','EXPECTED Hz'),element('span'));panel.append(head);
    for(const node of Object.keys(settings[side])){
      const row=element('div',undefined,'rate-rule'),current=element('div',undefined,'rate-current');
      const field=input(settings[side][node],`${node} ${side} expected Hz`,value=>{settings[side][node]=value;});
      field.required=true;field.dataset.rateNode=node;field.dataset.rateSide=side;
      const remove=button('×','Remove '+node+' '+side+' rule',()=>{delete settings[side][node];changed(true);render();});
      row.append(element('span',node,'topic-name rate-name'),current,field,remove);panel.append(row);
      updates.push(()=>{const severity=liveRate(current,topic,node,side==='pub'?'pub':'recv');row.className='rate-rule'+(severity?' rate-'+severity:'');});
    }
    const known=[...new Set(state.endpoints.filter(row=>row.topic===topic&&row.side===(side==='pub'?'pub':'recv')).map(row=>row.node).filter(Boolean))].sort();
    addForm(panel,'Node name',known,(node,rate)=>{if(Object.hasOwn(settings[side],node)){message='Node rule already exists';actions();return;}settings[side][node]=rate;changed(true);render();},true);
    return panel;
  }
  function renderPage(){
    sync();const query=$('#search').value.toLowerCase(),filter=$('#issues-only').checked,domain=$('#domain').value;
    const active=hideZeroHz()?new Set(shownEndpoints().filter(row=>!domain||domainLabel(row.domain_id)===domain).map(row=>row.topic)):null;
    const topics=Object.keys(draft.topics).filter(topic=>(!active||active.has(topic))&&(!query||[topic,...Object.keys(draft.topics[topic].pub),...Object.keys(draft.topics[topic].sub)].some(value=>value.toLowerCase().includes(query)))&&(!filter||issues(topic).length));
    const next=JSON.stringify([draft.revision,topics,topics.map(topic=>[Object.keys(draft.topics[topic].pub),Object.keys(draft.topics[topic].sub)])]);
    if(!cached||signature!==next){
      signature=next;updates=[];cached=element('div',undefined,'expected-rates');
      const header=element('div',undefined,'rate-topic-head');header.append(element('span','TOPIC'),element('span','CURRENT Hz'),element('span','EXPECTED Hz'),element('span'));cached.append(header);
      for(const topic of topics){
        const settings=draft.topics[topic],details=element('details',undefined,'rate-topic'),summary=element('summary'),current=element('div',undefined,'rate-current');
        details.open=expanded.get(topic)||false;details.dataset.rateTopic=topic;
        const field=input(settings.expected_rate,topic+' expected Hz',value=>{settings.expected_rate=value;});field.dataset.rateTopic=topic;
        const remove=button('×','Remove topic '+topic,()=>{delete draft.topics[topic];changed(true);render();});
        summary.append(element('span',topic,'topic-name rate-name'),current,field,remove);
        summary.addEventListener('click',event=>{if(event.target.closest('input')||event.target.closest('button'))return;event.preventDefault();details.open=!details.open;expanded.set(topic,details.open);});
        const alerts=issueLines(topic),columns=element('div',undefined,'rate-columns');columns.append(sidePanel(topic,settings,'pub'),sidePanel(topic,settings,'sub'));details.append(summary,alerts,columns);cached.append(details);
        updates.push(()=>{const severity=liveRate(current,topic,null,'pub');details.className='rate-topic'+(severity?' rate-'+severity:'');});
      }
      addForm(cached,'Topic name',[...new Set(state.endpoints.map(row=>row.topic))].sort(),(topic,rate)=>{if(Object.hasOwn(draft.topics,topic)){message='Topic already exists';actions();return;}draft.topics[topic]={expected_rate:rate||null,pub:{},sub:{}};expanded.set(topic,true);changed(true);render();});
    }
    updates.forEach(update=>update());$('#row-count').textContent=`${topics.length} configured topics`;
    return cached;
  }
  return {render:renderPage,actions};
})();
