// Static simulator. No calls to the operating system, SSH or the real API.
const demoFetch = (() => {
  const simulated = {pump:100, internal:30, radiator:63};
  let display = "default";
  const lights = [
    {type:"motherboard",name:"ASUS Aura",direct:true,mode:"Direct",
      zones:[{name:"Mainboard",target:"board",leds:8,color:"#73EDC9"}]},
    {type:"memory",name:"DDR5 RGB",direct:true,mode:"Direct",
      zones:["A2","B2"].map((name,i)=>({name,target:name,leds:12,color:["#8F9AFF","#52C5FA"][i]}))}
  ];
  const start = Math.floor(Date.now()/5000)*5;
  const changes = [{time:start,...simulated}];
  function row(time) {
    const n = (time-start)/5;
    const pulse = Math.exp(-Math.pow((((n+24)%90+135)%90-45)/4,2));
    const wave = Math.sin(n/11);
    const pwm = time < start ? {pump:100,internal:30+Math.round(9*pulse),radiator:61+Math.round(10*pulse+2*wave)} :
      changes.findLast(c=>c.time<=time) || simulated;
    return {time,cpu:Math.round((45+27*pulse+3*wave+1.6*Math.cos(n*1.7))*10)/10,
      liquid:28+wave*.5+pulse*.45,pump:Math.round(27.3*pwm.pump),internal:Math.round(63*pwm.internal),
      fan1:pwm.radiator*19,fan2:pwm.radiator*19+30,fan3:pwm.radiator*19,fan4:0,
      pump_pwm_pct:pwm.pump,internal_pwm_pct:pwm.internal,radiator_pwm_pct:pwm.radiator};
  }
  function range(a,b) {
    return Array.from({length:Math.max(0,1+Math.floor((b-a)/5))},(_,i)=>row(a+i*5));
  }
  function archive(now) {
    const peaks=[],buckets=[];
    for (let first=now-86400+5;first<=now;first+=300) {
      const rows=range(first,first+295), min={},max={},pwm_span={};
      for (const k of Object.keys(rows[0])) {
        if (k==="time") continue;
        const values=rows.map(s=>s[k]);
        min[k]=Math.min(...values); max[k]=Math.max(...values);
        if(k.endsWith("_pwm_pct")) pwm_span[k]=[first,first+295];
      }
      buckets.push({first,last:first+295,count:rows.length,min,max,pwm_span});
      const p=rows.reduce((a,b)=>a.cpu>b.cpu?a:b);
      const hour=Math.floor(buckets.length/12-0.01);
      if (!peaks[hour] || p.cpu>peaks[hour].cpu) peaks[hour]=p;
    }
    peaks.reverse();
    return {start:now-86400,end:now,buckets,peaks,pwm_peaks:peaks,workload_peaks:peaks,
      spikes:peaks.slice().sort((a,b)=>b.cpu-a.cpu).slice(0,10)};
  }
  const reply = data=>new Response(JSON.stringify(data),{headers:{"Content-Type":"application/json"}});
  return async (url,options={})=>{
    const route=new URL(url,"https://demo.invalid");
    const now=Math.floor(Date.now()/5000)*5;
    const body=options.body ? JSON.parse(options.body) : {};
    switch(route.pathname) {
      case "/api/status": return reply({server_time:now, samples:range(now-1795,now),after:null,
        lcd:{detected:true},aura:{detected:true},pwm_percent:simulated,pwm_limits:{pump:1,internal:1,radiator:1}});
      case "/api/cooling":
        if (Object.hasOwn(simulated,body.channel)) {
          simulated[body.channel]=body.target;
          changes.push({time:now,...simulated});
        }
        return reply({result:"confirmed"});
      case "/api/history/24h": return reply(archive(now));
      case "/api/history/peak": {
        const time=Number(route.searchParams.get("time")), end=Math.min(time+300,now);
        const samples=range(time-300,end).map(s=>({...s,workload:{start:s.time-5,busy_pct:s.cpu-20,guest_pct:0,
          processes:[{pid:123,name:"demo-render",cpu_pct:s.cpu-30,user:"demo"}],vms:[],vm_count:0}}));
        return reply({time,start:time-300,end,samples,complete_after_peak:end===time+300});
      }
      case "/api/history/24h.csv": {
        const rows=range(now-86395,now);
        return new Response([Object.keys(rows[0]),...rows.map(r=>Object.values(r))].join("\r\n"),{headers:{"Content-Type":"text/csv"}});
      }
      case "/api/lcd": display=body.mode==="off"?"off":"default"; // fall through
      case "/api/lcd/power": return reply({profile:display,can_on:true,can_off:true,firmware:"DEMO",checked_at:now});
      case "/api/openrgb": return reply({devices:lights});
      case "/api/openrgb/zone": {
        const zone=lights.flatMap(d=>d.zones).find(z=>z.target===body.target);
        zone.color=body.color.toUpperCase();
        return reply({zone:zone.name,color:zone.color});
      }
      case "/api/hardware": return reply({board:{name:"ROG Demo Board",vendor:"ASUS"},
        memory:["A2","B2"].map(location=>({part:"DDR5 RGB",bytes:32*1024**3,mt_s:5200,location})),
        coolers:[{name:"ROG RYUJIN II 360",id:"0b05:1988",port:"demo",features:["speed","display"],
          drivers:["rog_ryujin"],pwm_channels:3,sensors:[{label:"Pump speed",value:row(now).pump,unit:"rpm"}]}]});
      default: throw Error("No simulated data for "+route.pathname);
    }
  };
})();
