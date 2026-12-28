// An interrupted POST may already have committed. Only replay the read-only list.
export async function marketRequest(account:string, data:Record<string,unknown>, signal:AbortSignal) {
  const body=JSON.stringify(data);
  for(let attempt=0;;attempt++){
    try {
      const response=await fetch("/work/connectors",{
        method:"POST",cache:"no-store",redirect:"error",
        signal:AbortSignal.any([signal,AbortSignal.timeout(20000)]),
        headers:{"X-Galpi-Workspace":account,"Content-Type":"application/json"},body,
      });
      if(![502,503,504].includes(response.status)||attempt||data.action!=="market.list")
        return {response,result:await response.json()};
      await response.body?.cancel();
    }catch(error){
      if(signal.aborted||attempt||data.action!=="market.list")throw error;
    }
    await new Promise(resolve=>setTimeout(resolve,300));
    signal.throwIfAborted();
  }
}
