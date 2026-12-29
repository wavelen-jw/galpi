// Runs in a separate Chromium context on the loopback origin. Only the
// application module retries. Count every fetch, including connection errors.
({api, sid, workspace, seconds}) => {
  const headers = {"X-Galpi-Workspace":workspace, "X-Soak":"1"};
  const drafts = app.composerDrafts(workspace);
  const receipt = app.openingReceipt(drafts);
  const start = performance.now();
  const elapsed = () => performance.now()-start;
  const stats = {read:[],write:[]};
  const native = window.fetch.bind(window);
  const active = {};
  window.fetch = async (url, init) => {
    const op = active[init.method==="GET" ? "read" : "write"];
    op.attempts++;
    const key = new Headers(init.headers).get("X-Galpi-Request");
    if (init.method==="POST") {
      if (!key || (op.key && key!==op.key)) throw Error("receipt changed");
      op.key=key;
    }
    const sent = elapsed();
    const r = await native(url,init);
    if(r.ok) {
      op.headers++;
      op.sent = sent;
      op.received = elapsed();
      op.server = Number(r.headers.get("X-Soak-Server-Ms"));
    }
    return r;
  };
  async function loop(mode, pause) {
    while (!seconds || elapsed()<seconds*1000) {
      const op = active[mode] = {attempts:0,headers:0,ok:false};
      const t = elapsed();
      op.start = t;
      try {
        if(mode==="read") {
          const blob = await app.downloadFile(api+"/files/"+sid+"/download",headers,app.downloadBlob);
          op.verified = elapsed();
          if(await blob.text()!=="load fixture") throw Error("bad file");
        } else {
          const text = "load "+(stats.write.length+1);
          const r = await app.postTurn(api+"/chats/new/send", headers,
            {text, model:"solar", approve:true, files:[]}, {common:true,preview:false,opening:true,receipt});
          if(drafts.read("pending/opening")) throw Error("receipt not retired");
          op.chat = r.headers.get("X-Galpi-Chat");
          op.turn = r.headers.get("X-Galpi-Turn");
          const done = await app.readReply(r.body,{start(){},progress(){},text(){ op.first ??= elapsed(); }});
          if(!op.chat || !op.turn || done.turn!==op.turn || done.status!=="completed")
            throw Error("bad receipt");
        }
        op.ok=true;
      } catch(e) {
        op.error=e.name;
      }
      delete op.key;
      op.ms=elapsed()-t;
      stats[mode].push(op);
      if (!seconds) return;
      await new Promise(resolve=>setTimeout(resolve,Math.min(pause,seconds*1000-elapsed())));
    }
  }
  window.stats=stats;
  if (!seconds) {
    window.round = async () => {
      await loop("read");
      await Promise.all([loop("write"), new Promise(r=>setTimeout(r,30)).then(()=>loop("read"))]);
      await loop("read");
    };
    return;
  }
  window.finished=Promise.all([loop("read",200),loop("write",5000)]).then(()=>elapsed());
}
