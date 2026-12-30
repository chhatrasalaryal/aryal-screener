/* Small chart drawer: candles, volume, averages, crosshair; and simple lines. No outside library. */
(function(){
"use strict";
var css=function(n){return getComputedStyle(document.documentElement).getPropertyValue(n).trim()};
var COL={9:"#E5A11B",21:"#3B82C4",50:"#8A5BD1",200:"#C2571A"};
function fit(cv){var r=cv.getBoundingClientRect(),d=window.devicePixelRatio||1;cv.width=Math.max(1,r.width*d);cv.height=Math.max(1,r.height*d);var g=cv.getContext("2d");g.setTransform(d,0,0,d,0,0);g.clearRect(0,0,r.width,r.height);return[g,r.width,r.height]}
function ema(c,n){var k=2/(n+1),s=0,o=[],e;for(var i=0;i<c.length;i++){if(i<n){s+=c[i];e=s/(i+1)}else e+=k*(c[i]-e);o.push(i>=n-1?e:null)}return o}
function sma(c,n){var s=0;return c.map(function(v,i){s+=v;if(i>=n)s-=c[i-n];return i>=n-1?s/n:null})}
function avg(c,n){return n>=50?sma(c,n):ema(c,n)}
function nice(lo,hi,n){var st=Math.pow(10,Math.floor(Math.log10((hi-lo)/n))),e=(hi-lo)/n/st;st*=e>7?10:e>3.5?5:e>1.5?2:1;var o=[];for(var v=Math.ceil(lo/st)*st;v<=hi;v+=st)o.push(v);return o}
var M=["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];
function dt(t){t=String(t);return +t.slice(6)+" "+M[+t.slice(4,6)-1]+" "+t.slice(0,4)}
function fmt(v){return v>=1000?v.toLocaleString("en-IN",{maximumFractionDigits:0}):v.toFixed(v<10?2:1)}
function vol(v){return v>=1e7?(v/1e7).toFixed(1)+" Cr":v>=1e5?(v/1e5).toFixed(1)+" L":v>=1e3?(v/1e3).toFixed(0)+"K":String(v)}
function candles(cv,d,o){
  o=o||{};var a=fit(cv),g=a[0],W=a[1],H=a[2],mini=o.mini,n=Math.min(o.n||130,d.c.length),i0=d.c.length-n,R=mini?0:58,B=mini?0:20,pw=W-R,ph=H-B,vh=ph*(mini?.16:.18),kh=ph-vh-6;
  var h=d.h.slice(i0),l=d.l.slice(i0),c=d.c.slice(i0),op=d.o.slice(i0),v=d.v.slice(i0),t=d.t.slice(i0),L=(o.avg||[21,50]).map(function(k){return[k,avg(d.c,k).slice(i0)]});
  var hi=Math.max.apply(0,h),lo=Math.min.apply(0,l);if(o.level&&o.level>lo*.8&&o.level<hi*1.2){hi=Math.max(hi,o.level);lo=Math.min(lo,o.level)}var pad=(hi-lo)*.05||1;hi+=pad;lo=Math.max(lo-pad,lo*.97);
  var lg=o.log,f=lg?Math.log:function(x){return x},y=function(p){return 4+(f(hi)-f(p))/(f(hi)-f(lo))*(kh-4)},s=pw/n,x=function(i){return(i+.5)*s},vm=Math.max.apply(0,v)||1,U=css("--up"),D=css("--dn"),G=css("--line"),T=css("--mute");
  g.font="11.5px Archivo,sans-serif";
  if(!mini){g.strokeStyle=G;g.fillStyle=T;g.lineWidth=1;nice(lo,hi,6).forEach(function(p){var q=Math.round(y(p))+.5;g.beginPath();g.moveTo(0,q);g.lineTo(pw,q);g.stroke();g.fillText(fmt(p),pw+6,q+4)});
    var pm="",lx=-99;t.forEach(function(q,i){var m=String(q).slice(0,6);if(m!==pm){if(pm&&x(i)-lx>54&&x(i)<pw-30){g.fillText(M[+m.slice(4)-1]+(m.slice(4)==="01"||lx<0?" "+m.slice(2,4):""),x(i),H-5);lx=x(i)}pm=m}})}
  var bw=Math.max(1,Math.min(s*.68,13));
  for(var i=0;i<n;i++){var up=c[i]>=op[i];g.fillStyle=g.strokeStyle=up?U:D;g.globalAlpha=.32;g.fillRect(x(i)-bw/2,ph-v[i]/vm*vh,bw,v[i]/vm*vh);g.globalAlpha=1;g.lineWidth=1;g.beginPath();g.moveTo(x(i),y(h[i]));g.lineTo(x(i),y(l[i]));g.stroke();var a1=y(Math.max(c[i],op[i])),a2=y(Math.min(c[i],op[i]));g.fillRect(x(i)-bw/2,a1,bw,Math.max(1,a2-a1))}
  L.forEach(function(q){g.strokeStyle=COL[q[0]]||T;g.lineWidth=mini?1.1:1.5;g.beginPath();var on=0;q[1].forEach(function(p,i){if(p==null||p<lo||p>hi){on=0;return}on?g.lineTo(x(i),y(p)):g.moveTo(x(i),y(p));on=1});g.stroke()});
  if(o.level){g.setLineDash([5,4]);g.strokeStyle=css("--gold");g.lineWidth=1.3;g.beginPath();g.moveTo(0,y(o.level));g.lineTo(pw,y(o.level));g.stroke();g.setLineDash([]);if(!mini&&o.levelName){g.fillStyle=css("--gold");g.fillText(o.levelName+" "+fmt(o.level),6,y(o.level)-5)}}
  if(!mini){var q=y(c[n-1]);g.fillStyle=c[n-1]>=op[n-1]?U:D;g.fillRect(pw,q-9,R,18);g.fillStyle=css("--card");g.fillText(fmt(c[n-1]),pw+6,q+4);
    if(o.at!=null){var k=Math.max(0,Math.min(n-1,Math.floor(o.at/s)));g.strokeStyle=T;g.setLineDash([3,3]);g.beginPath();g.moveTo(x(k),0);g.lineTo(x(k),ph);g.stroke();g.setLineDash([])}
    var z=o.at!=null?k:n-1,pc=z?c[z-1]:(i0?d.c[i0-1]:op[z]);
    if(o.read)o.read(dt(t[z])+"  Open "+fmt(op[z])+"  High "+fmt(h[z])+"  Low "+fmt(l[z])+"  Close "+fmt(c[z])+"  "+((c[z]/pc-1)*100).toFixed(1)+"%  Volume "+vol(v[z]))}
}
function big(cv,d,o){var paint=function(at){o.at=at;candles(cv,d,o)};cv.onpointermove=function(e){paint(e.offsetX)};cv.onpointerleave=function(){paint(null)};paint(null);return paint}
/* rows: [[iso date, value], ...] ; o.bars draws columns, o.marks = [[value,label]] */
function line(cv,rows,o){
  o=o||{};var draw=function(at){var a=fit(cv),g=a[0],W=a[1],H=a[2],R=46,B=18,pw=W-R,ph=H-B,v=rows.map(function(r){return r[1]}),n=v.length;if(!n)return;
    var hi=Math.max.apply(0,v),lo=Math.min.apply(0,v);(o.marks||[]).forEach(function(m){hi=Math.max(hi,m[0]);lo=Math.min(lo,m[0])});if(o.bars){hi=Math.max(hi,0);lo=Math.min(lo,0)}var p=(hi-lo)*.06||1;hi+=p;lo-=p;
    var y=function(q){return 4+(hi-q)/(hi-lo)*(ph-4)},s=pw/n,x=function(i){return(i+.5)*s},T=css("--mute");g.font="11.5px Archivo,sans-serif";g.fillStyle=T;g.strokeStyle=css("--line");g.lineWidth=1;
    nice(lo,hi,4).forEach(function(q){g.beginPath();g.moveTo(0,y(q));g.lineTo(pw,y(q));g.stroke();g.fillText(Math.abs(q)>=10000?(q/1000).toFixed(0)+"k":+q.toFixed(2),pw+5,y(q)+4)});
    var st=Math.max(1,Math.ceil(n/(pw/78)));for(var i=0;i<n;i+=st){if(x(i)<pw-50){var d=rows[i][0];g.fillText(M[+d.slice(5,7)-1]+" "+d.slice(2,4),x(i),H-4)}}
    if(o.bars){v.forEach(function(q,i){g.fillStyle=q>0?css("--up"):css("--dn");g.globalAlpha=o.forming&&i===n-1?.35:1;var z=y(0);g.fillRect(x(i)-Math.max(1,s*.36),Math.min(z,y(q)),Math.max(1.5,s*.72),Math.max(1,Math.abs(y(q)-z)))});g.globalAlpha=1}
    else{g.strokeStyle=o.color||css("--ac");g.lineWidth=1.7;g.beginPath();v.forEach(function(q,i){i?g.lineTo(x(i),y(q)):g.moveTo(x(i),y(q))});g.stroke()}
    (o.marks||[]).forEach(function(m){g.setLineDash([5,4]);g.strokeStyle=css("--gold");g.beginPath();g.moveTo(0,y(m[0]));g.lineTo(pw,y(m[0]));g.stroke();g.setLineDash([]);g.fillStyle=css("--gold");g.fillText(m[1],4,y(m[0])-4)});
    if(at!=null){var k=Math.max(0,Math.min(n-1,Math.floor(at/s))),tx=rows[k][0].split("-").reverse().join(" ").replace(/ (\d\d) /,function(_,m){return" "+M[+m-1]+" "})+"   "+v[k]+(o.unit||"");g.strokeStyle=T;g.beginPath();g.moveTo(x(k),0);g.lineTo(x(k),ph);g.stroke();var w=g.measureText(tx).width+12,bx=Math.min(Math.max(0,x(k)-w/2),pw-w);g.fillStyle=css("--ink");g.fillRect(bx,0,w,20);g.fillStyle=css("--bg");g.fillText(tx,bx+6,14)}};
  cv.onpointermove=function(e){draw(e.offsetX)};cv.onpointerleave=function(){draw(null)};draw(null)}
window.Chart_={candles:candles,big:big,line:line,vol:vol,COL:COL};
})();
