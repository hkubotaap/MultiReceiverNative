(function(root){
  'use strict';
  function matches(item, filter){
    return (!filter.query || filter.query.toLowerCase().trim().split(/\s+/).every(term=>item.name.toLowerCase().includes(term))) &&
      (!filter.from || item.date >= filter.from) && (!filter.to || item.date <= filter.to) &&
      (Number(item.seconds)||0) >= (Number(filter.seconds)||0);
  }
  class RecordingQueue {
    constructor(){this.known=new Set();this.played=new Set();this.pending=[];this.initialized=false;}
    ingest(items, filter, automatic){
      const incoming=items.filter(item=>!this.known.has(item.id));
      for(const item of items)this.known.add(item.id);
      if(this.initialized && automatic)this.add(incoming,filter);
      this.initialized=true;this.retain(items,filter);
    }
    add(items,filter,explicit=false){
      for(const item of [...items].sort((a,b)=>a.name.localeCompare(b.name)))
        if(matches(item,filter)&&!this.pending.includes(item.id)&&(explicit||!this.played.has(item.id)))this.pending.push(item.id);
    }
    retain(items,filter){const allowed=new Set(items.filter(item=>matches(item,filter)).map(item=>item.id));this.pending=this.pending.filter(id=>allowed.has(id));}
    next(items,filter){while(this.pending.length){const id=this.pending.shift(),item=items.find(item=>item.id===id);if(item&&matches(item,filter)){this.played.add(id);return item;}}return null;}
    clear(){this.pending=[];}
  }
  const api={matches,RecordingQueue};if(typeof module!=='undefined'&&module.exports)module.exports=api;else root.T98Recording=api;
})(typeof window!=='undefined'?window:globalThis);
