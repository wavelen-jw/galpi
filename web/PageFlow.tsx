import { useEffect, useRef } from "react";

// Two fans of dots fold in towards the spine of the preview. Draw in CSS
// pixels and batch each row into one path, independent of the display's DPI.
function drawPages(ctx:CanvasRenderingContext2D,w:number,h:number,time:number,pointer:number) {
  ctx.clearRect(0,0,w,h);
  const colors=ctx.createLinearGradient(0,0,w,0);
  colors.addColorStop(0,"#337bf8");
  colors.addColorStop(.23,"#635bf8");
  colors.addColorStop(.5,"#8c60f5");
  colors.addColorStop(.76,"#9651f1");
  colors.addColorStop(1,"#5674ff");
  ctx.fillStyle=colors;
  const steps=Math.min(122,Math.ceil(w/(w<740?11:15)));
  for (const side of [-1,1]) {
    const phase=time*.72+side*.9;
    for (let row=0;row<30;row++) {
      const z=row/29;
      const bend=Math.sin(phase+z*3);
      const turn=Math.cos(phase+z*4);
      const radius=(w<740 ? .68 : .96)+z*.59;
      ctx.beginPath();
      // Shear the rows so their folds do not collapse into vertical bars.
      for (let j=0;j<=steps+5;j++) {
        const t=(j+z*5.5-5)/steps;
        if (t<0 || t>1.01) continue;
        const x=w*.5*(1+side*t);
        const wave=Math.sin(t*6.6+z*3.7+phase*.6);
        const y=h*(.8-.34*t+.39*(z-.5)*t+.12*wave*t+
          (.066*bend-.072*side*pointer)*t+.055*turn*Math.sin(t*Math.PI));
        ctx.moveTo(x+radius,y);
        ctx.arc(x,y,radius,0,Math.PI*2);
      }
      ctx.globalAlpha=.2+.52*Math.sin(z*Math.PI);
      ctx.fill();
    }
  }
}

export function PageFlow({paused}:{paused:boolean}) {
  const canvas=useRef<HTMLCanvasElement>(null);
  const motion=useRef({elapsed:0,pointer:0});
  useEffect(()=>{
    const el=canvas.current!;
    const ctx=el.getContext("2d");
    if (!ctx) return;
    const hero=el.closest("section");
    if (!hero) return;
    const state=motion.current;
    const reduced=matchMedia("(prefers-reduced-motion: reduce)");
    let width=0,height=0,last=0,frame=0,target=state.pointer,inView=false;
    const draw=()=>drawPages(ctx,width,height,state.elapsed,state.pointer);
    const resize=()=>{
      width=el.clientWidth;
      height=el.clientHeight;
      const ratio=Math.min(devicePixelRatio,1.5);
      el.width=Math.round(width*ratio);
      el.height=Math.round(height*ratio);
      ctx.setTransform(ratio,0,0,ratio,0,0);
      draw();
    };
    const tick=(now:number)=>{
      if (now-last>=1000/24) {
        state.elapsed+=Math.min(now-last,80)/1000;
        state.pointer+=(target-state.pointer)*.12;
        last=now;
        draw();
      }
      frame=requestAnimationFrame(tick);
    };
    const sync=()=>{
      cancelAnimationFrame(frame);
      if (inView && !paused && !reduced.matches) frame=requestAnimationFrame(tick);
    };
    const move=(event:PointerEvent)=>{
      if (width && event.pointerType==="mouse") target=event.clientX/width*2-1;
    };
    const reset=()=>{target=0;};
    const viewport=new IntersectionObserver(([entry])=>{
      inView=entry.isIntersecting;
      sync();
    });
    viewport.observe(el);
    const observer=new ResizeObserver(resize);
    observer.observe(el);
    hero.addEventListener("pointermove",move);
    hero.addEventListener("pointerleave",reset);
    reduced.addEventListener("change",sync);
    return ()=>{
      viewport.disconnect();
      observer.disconnect();
      hero.removeEventListener("pointermove",move);
      hero.removeEventListener("pointerleave",reset);
      reduced.removeEventListener("change",sync);
      cancelAnimationFrame(frame);
    };
  },[paused]);
  return <canvas className="intro-pages" aria-hidden="true" ref={canvas}/>;
}
