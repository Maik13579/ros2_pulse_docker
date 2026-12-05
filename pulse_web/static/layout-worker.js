"use strict";
importScripts("/viz-global.js");
const ready=Viz.instance();
onmessage=async event=>{
  const {id,dot,engine="dot"}=event.data;
  try{const viz=await ready;postMessage({id,svg:viz.renderString(dot,{format:"svg",engine})});}
  catch(error){postMessage({id,error:String(error.message||error)});}
};
