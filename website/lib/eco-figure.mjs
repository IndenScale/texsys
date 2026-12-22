// Public, deterministic projection of T04. The film and web view share this drawing.
export const stages = [
  ["baseline","原设计","两台机柜，每柜 135 kW","每柜 18 条支路。先确认液冷需求和母线压降都在限值内。"],
  ["upgrade","扩容","升至 180 kW，五项违规","同时缩小主管、改变馈线和 Pod 负荷。两柜流量与热平衡均超限，母线压降也越界。"],
  ["partial","增支路","热缺口归零，压降仍超限","每柜从 18 条支路增至 24 条。液冷问题消除，配电侧仍不满足要求。"],
  ["repaired","联合修复","保住 180 kW，已查项通过","保留新增支路，恢复 200 mm 主管，选用低电阻、高载流量馈线。"],
  ["missing","缺型号","少一个型号，结论变了","将一号柜接头型号留空。支路资格与可带走的热量未知，热平衡也无法判定。"],
];
export const labels={pass:"通过",fail:"未通过",indeterminate:"无法判定"};
export const value=(n,d=2)=>n==null?"—":n.toFixed(d);
export const colors={pass:"#59e4b0",fail:"#ff886c",indeterminate:"#ffcf6a"};
export function screen(c){
  const r=c.racks[0];
  return [
    ["单支路所需流量",value(r.branch_flow_lpm),"L/min",r.max_branch_flow_lpm==null?"上限未知":`上限 ${r.max_branch_flow_lpm}`,r.branch_flow_lpm==null?null:r.branch_flow_lpm>r.max_branch_flow_lpm],
    ["单柜液冷热缺口",value(r.heat_deficit_kw),"kW","目标 0",r.heat_deficit_kw==null?null:r.heat_deficit_kw>0],
    ["母线压降",value(c.vdrop_pct,3),"%",`上限 ${c.max_vdrop_pct}%`,c.vdrop_pct>c.max_vdrop_pct],
    ["馈线电流",value(c.current_a,1),"A",`额定 ${c.ampacity_a}`,c.current_a>c.ampacity_a],
  ];
}
export function diagram(c,phase=0){
  const line=(path,stroke,width=2,other="")=>`<path d="${path}" fill="none" stroke="${stroke}" stroke-width="${width}" ${other}/>`;
  const text=(x,y,s,size=15,color="#b4c8db",align="start")=>`<text x="${x}" y="${y}" font-size="${size}" fill="${color}" text-anchor="${align}">${s}</text>`;
  const paint=(n,limit,regular)=>n==null?colors.indeterminate:n>limit?colors.fail:regular;
  const elec=paint(c.vdrop_pct,c.max_vdrop_pct,"#fdd18d");
  const coolant="#52dafa",back="#9284ef",grid="#1c354e";
  const bus="M76 66H690", header="M76 348H690";
  const trace=(p,col,w=4)=>line(p,col,w)+line(p,"#ffffff",1.7,`stroke-dasharray="4 40" stroke-dashoffset="${-phase}" opacity=".78"`);
  function rack(r,x){
    const tint=paint(r.branch_flow_lpm,r.max_branch_flow_lpm,coolant);
    const n=r.branch_count;
    const pitch=180/n;
    const trays=Array.from({length:n},(_,i)=>{
      const y=119+(i+.5)*pitch;
      return `<path d="M8 ${y}H170" stroke="${tint}" stroke-width="1.2" opacity=".8"/>
      <rect x="24" y="${y-pitch*.37}" width="128" height="${pitch*.74}" rx="1" fill="#234763" stroke="#45708d" stroke-width=".65"/>
      <path d="M32 ${y}h16m4 0h52m6 0h20" stroke="#6f97b8" stroke-width="1.2"/>
      <circle cx="143" cy="${y}" r="1.65" fill="${tint}"/>`;
    }).join("");
    return `<g transform="translate(${x} 0)">${text(89,42,r.id,16,"#ffffff","middle")}
      ${line("M89 66V100",elec,4)}<circle cx="89" cy="66" r="5" fill="${elec}"/>
      <rect x="14" y="93" width="148" height="233" fill="#0a1e32" stroke="#7395b3" stroke-width="1.5"/>
      ${text(88,112,r.rack_kw+" kW",15,"#ffffff","middle")}
      ${trays}${trace("M8 348V120",tint,4)}${line("M170 120V363",back,3)}
      <circle cx="8" cy="348" r="5" fill="${tint}"/><circle cx="170" cy="363" r="4" fill="${back}"/>
      ${text(88,318,`${n} x ${r.coupler_family?r.coupler_family.toUpperCase():"?"}`,14,tint,"middle")}
    </g>`;
  }
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 760 410" width="760" height="410" font-family="Menlo,DejaVu Sans Mono,monospace" role="img" aria-label="两台液冷机柜的馈线与供回液支路示意">
    <rect width="760" height="410" fill="#0d2237"/>
    <path d="${Array.from({length:33},(_,i)=>`M${i*24} 0v410 M0 ${i*24}h760`).join("")}" fill="none" stroke="${grid}" opacity=".62"/>
    ${text(29,42,"DC-BUS-1",14,elec)}${trace(bus,elec,5)}
    ${text(724,42,`${value(c.vdrop_pct,3)} %`,15,elec,"end")}
    ${trace(header,coolant,5)}${line("M76 363H690",back,3)}
    ${text(28,392,`HDR-N  /  Ø ${c.header_diameter_mm} mm`,14,coolant)}
    ${text(729,392,"SUPPLY   /   RETURN",14,"#aec2d7","end")}
    ${rack(c.racks[0],150)}${rack(c.racks[1],433)}
    <g fill="#0d2237" stroke-width="2"><circle cx="76" cy="66" r="12" stroke="${elec}"/><circle cx="76" cy="348" r="12" stroke="${coolant}"/></g>
    ${line("M69 66h14m-7 -7v14",elec)}${line("M71 341l11 7 -11 7z",coolant)}
    ${line("M690 60v12",elec,3)}${line("M690 341v14",coolant,3)}${line("M690 357v12",back,3)}
  </svg>`;
}
