(() => {
  'use strict';
  const lerp=(a,b,t)=>a+(b-a)*t;
  const clamp=x=>Math.max(0,Math.min(1,x));
  const ease=x=>{x=clamp(x);return x*x*x*(x*(x*6-15)+10);};
  const mix=(a,b,t)=>a.map((v,i)=>lerp(v,b[i],t));
  const pointMix=(a,b,t)=>[lerp(a[0],b[0],t),lerp(a[1],b[1],t)];
  function splitCubic(p,t){const a=pointMix(p[0],p[1],t),b=pointMix(p[1],p[2],t),c=pointMix(p[2],p[3],t),d=pointMix(a,b,t),e=pointMix(b,c,t),f=pointMix(d,e,t);return [[p[0],a,d,f],[f,e,c,p[3]]];}
  function contour(p){const result=p.slice(0,2);for(let n=0;n<2;n++){const q=n===0?[[p[0],p[1]],[p[2],p[3]],[p[4],p[5]],[p[6],p[7]]]:[[p[6],p[7]],[p[8],p[9]],[p[10],p[11]],[p[12],p[13]]];const [a,rest]=splitCubic(q,1/3),[b,c]=splitCubic(rest,.5);for(const part of [a,b,c])result.push(...part.slice(1).flat());}return result;}
  function polygon(points){const result=points[0].slice();for(let i=1;i<=points.length;i++){const a=points[i-1],b=points[i%points.length];result.push(...pointMix(a,b,1/3),...pointMix(a,b,2/3),...b);}return result;}
  function eyePath(v){let d=`M ${v[0]} ${v[1]}`;for(let i=2;i<v.length;i+=6)d+=` C ${v.slice(i,i+6).join(' ')}`;return d+' Z';}
  const line=v=>'M '+v.slice(0,2).join(' ')+' '+Array.from({length:v.length/2-1},(_,i)=>'L '+v.slice(i*2+2,i*2+4).join(' ')).join(' ');
  const base={
    eye:contour([696,716,754,678,821,725,860,800,793,801,744,772,696,716]),
    closed:contour([696,716,747,767,809,810,860,800,809,813,747,770,696,716]),
    mouth:[686,851,718,906,752,891,781,940,816,925,846,974,881,959,910,1001,956,1012],
    brow:[704,680,774,677,851,750],browOpacity:0,blush:0,tear:0,hands:0,tilt:0,y:0,near:0,far:0,motion:1,blink:1,laugh:0,gaze:1,heat:0,anger:0,face:1,yes:0,no:0,wtf:0,overload:0
  };
  const pose=changes=>({...base,...changes});
  const shyEye=polygon([[720,710],[830,776],[736,805],[732,792],[804,773],[713,721]]);
  const laughEye=contour([703,766,751,684,820,715,861,790,817,731,757,709,703,766]);
  const states={
    calm:{name:'Спокойствие',description:'Слушает и спокойно моргает.',pose:pose({})},
    happy:{name:'Радость',description:'Улыбается и мягко щурится.',pose:pose({eye:contour([696,751,754,650,830,705,860,800,802,746,751,715,696,751]),closed:contour([696,751,751,707,814,741,860,800,814,744,751,710,696,751]),mouth:[686,849,717,896,752,881,782,934,817,919,847,969,882,954,911,996,968,975],blush:.15,tilt:1,motion:1.15,near:-1,far:-.5})},
    shy:{name:'Смущение',description:'Зажмуривается, светится румянцем и робко сводит указательные пальцы. Лапки повёрнуты тыльной стороной к зрителю.',pose:pose({eye:shyEye,closed:shyEye,mouth:[721,881,739,921,762,905,786,946,812,928,836,967,861,950,887,986,921,980],blush:1,hands:1,tilt:3,y:18,near:3.5,far:-4,motion:.65,blink:0,gaze:0})},
    aroused:{name:'Возбуждение',description:'Счастливо жмурится. Вокруг мордочки кружат сердечки.',pose:pose({eye:polygon([[727,680],[845,793],[713,810],[709,790],[802,780],[710,697]]),closed:shyEye,mouth:[688,842,720,880,751,865,783,911,814,894,848,938,884,918,917,956,979,919],brow:[703,672,751,614,855,705],browOpacity:.4,heat:1,tilt:1,y:4,near:6,far:-7,motion:1.55,blink:0,gaze:0})},
    laugh:{name:'Смех',description:'Глаз уже зажмурен дугой. Открытая улыбка двигается в такт смеху, голова слегка вздрагивает.',pose:pose({eye:laughEye,closed:laughEye,mouth:[685,850,715,875,750,861,781,904,816,887,849,932,885,912,918,954,973,938],blush:.45,tilt:-1,y:-3,near:-1,far:1.5,motion:1.5,blink:0,laugh:1,gaze:0})},
    sad:{name:'Грусть',description:'Веки и уши опущены. Взгляд печальный, моргание медленнее, улыбка гаснет.',pose:pose({eye:contour([700,750,750,779,808,786,856,780,815,821,747,815,700,750]),closed:contour([700,750,753,805,815,819,856,780,815,822,753,808,700,750]),mouth:[701,903,730,892,758,920,787,908,814,938,843,926,869,958,901,953,927,1002],brow:[703,710,750,674,848,752],browOpacity:.62,tear:.32,tilt:3,y:16,near:7,far:-7,motion:.35,gaze:.25})},
    annoyed:{name:'Недовольство',description:'Узкий прищур, нахмуренная бровь и красный анимешный знак злости у основания уха. Знак мягко пульсирует.',pose:pose({eye:contour([697,742,751,754,811,780,861,805,809,814,749,788,697,742]),closed:contour([697,742,753,779,812,812,861,805,812,815,753,782,697,742]),mouth:[698,884,727,915,755,906,784,939,812,930,843,960,872,950,900,974,943,983],brow:[696,706,774,727,863,777],browOpacity:.9,tilt:-1.8,y:4,near:6.5,far:-5,motion:.35,gaze:.2,anger:1})},
    curious:{name:'Любопытство',description:'Широко раскрывает глаз, приподнимает бровь и наклоняет голову. Иногда моргает дважды.',pose:pose({eye:contour([699,742,737,654,827,668,861,787,810,836,735,815,699,742]),closed:contour([699,742,749,799,814,822,861,787,814,825,749,802,699,742]),mouth:[710,870,738,902,766,892,795,925,823,916,850,948,878,938,905,963,945,959],brow:[704,678,766,623,848,714],browOpacity:.7,tilt:-4,y:-5,near:-3,far:2,motion:.8,gaze:2})},
    yes:{name:'YES',description:'Утвердительный кивок и светящаяся надпись на визоре. В этом режиме вместо мимики — только YES.',pose:pose({face:0,yes:1,blink:0,gaze:0,motion:.5,near:-1,far:.5})},
    no:{name:'NO',description:'Спокойное покачивание головы и светящаяся надпись на визоре. Вместо глаз и рта — только NO.',pose:pose({face:0,no:1,blink:0,gaze:0,motion:.4,near:1,far:-1})},
    overload:{name:'Перегрузка',description:'Синий экран на визоре, крутится индикатор, из-под ушей выходит пар.',pose:pose({face:0,overload:1,blink:0,gaze:0,motion:.65,tilt:3,near:-4,far:4})},
    wtf:{name:'WTF',description:'Надпись WTF на визоре, недоумённый наклон головы и слегка поднятое ухо.',pose:pose({face:0,wtf:1,blink:0,gaze:0,motion:.5,tilt:-3,near:-2.5,far:1.5})}
  };
  function blendPose(a,b,t){const result={};for(const key of Object.keys(a))result[key]=Array.isArray(a[key])?mix(a[key],b[key],t):lerp(a[key],b[key],t);return result;}
  function blinkEnvelope(t,duration=280){if(t<0||t>duration)return 0;const p=t/duration;if(p<.32)return ease(p/.32);if(p<.43)return 1;return 1-ease((p-.43)/.57);}
  const settings={calm:[5800,2100,280],happy:[5100,1550,270],sad:[7200,3050,410],annoyed:[6300,2450,220],curious:[5700,2300,260]};
  let time=0, paused=false;
  const reduced=matchMedia('(prefers-reduced-motion: reduce)');
  const OVERLOAD = `<defs>
<linearGradient id="__ID__-blue" x1=".2" y1="0" x2=".8" y2="1">
 <stop stop-color="#081586"/><stop offset=".55" stop-color="#112deb"/><stop offset="1" stop-color="#081e9c"/>
</linearGradient>
<clipPath id="__ID__-glass"><path d="M602 661 Q690 535 778 570 Q918 614 966 685 Q1060 820 1134 935 Q1084 1047 934 1107 Q819 1061 621 936 Q590 904 598 847 Q631 742 602 661Z"/></clipPath>
<pattern id="__ID__-scan" width="12" height="12" patternUnits="userSpaceOnUse"><path d="M0 0H12" stroke="#90dfff" stroke-width="2" opacity=".34"/></pattern>
</defs>
<g class="overload" opacity="0">
 <g clip-path="url(#__ID__-glass)">
  <rect x="580" y="540" width="570" height="590" fill="url(#__ID__-blue)"/>
  <rect x="580" y="540" width="570" height="590" fill="url(#__ID__-scan)"/>
  <g transform="translate(833 815) rotate(29) skewX(-8)" fill="#efffff">
   <text x="-172" y="-62" font-family="monospace" font-size="94" font-weight="bold">404</text>
   <path d="M-163 -20h182m-182 18h122m-122 18h160m-160 18h95m12 0h34m-141 21h103" stroke="#d6f5ff" stroke-width="7"/>
   <g transform="translate(102 -26)">
    <circle r="65" fill="none" stroke="#68baff" stroke-width="11" opacity=".4"/>
    <circle class="spinner" r="65" fill="none" stroke="#fff" stroke-width="11" stroke-linecap="round" stroke-dasharray="255 154"/>
   </g>
   <rect x="55" y="75" width="122" height="12" rx="6" fill="#699eff"/>
   <rect class="progress" x="55" y="75" width="66" height="12" rx="6"/>
   <path d="M-117 132l32 21 29-20 32 19 29-19 32 19 29-19 32 19 25-18" fill="none" stroke="#f8ffff" stroke-width="11" stroke-linecap="round" stroke-linejoin="round"/>
  </g>
  <path d="M665 603Q823 538 936 704Q799 631 665 603" fill="#acdeff" opacity=".28"/>
  <path class="glitch" fill="#86faff" d="M570 738h440v12H570zM842 776h272v6H842zM699 961h460v10H699z"/>
 </g>
 <g fill="#e2deff" stroke="#7862cc" stroke-width="6">
 <path class="steam-r" d="M0 4 Q10 -35 33 -39 C4 -100 82 -114 95 -78 C130 -109 176 -55 140 -30 C184 -2 122 39 92 15 Q54 -7 0 4Z"/>
 <path class="steam-l" d="M0 4 Q10 -35 33 -39 C4 -100 82 -114 95 -78 C130 -109 176 -55 140 -30 C184 -2 122 39 92 15 Q54 -7 0 4Z"/>
 </g>
</g>`;
  const SVG_TEMPLATE="<svg xmlns=\"http://www.w3.org/2000/svg\" viewBox=\"0 0 1280 1460\" class=\"delta-face-svg\" data-emotion=\"calm\" role=\"img\" aria-hidden=\"true\"><defs><image id=\"__ID__-head-texture\" width=\"1280\" height=\"1280\" href=\"/static/delta-face-head.webp\"/><image id=\"__ID__-paws-texture\" width=\"1800\" height=\"900\" data-src=\"/static/delta-face-paws.webp\"/><filter id=\"__ID__-led-glow\" x=\"-45%\" y=\"-50%\" width=\"190%\" height=\"200%\"><feGaussianBlur stdDeviation=\"5.5\" result=\"blur\"/><feMerge><feMergeNode in=\"blur\"/><feMergeNode in=\"SourceGraphic\"/></feMerge></filter><linearGradient id=\"__ID__-led\" x1=\"0\" y1=\"0\" x2=\"1\" y2=\"1\"><stop stop-color=\"#f3afff\"/><stop offset=\".52\" stop-color=\"#e465ff\"/><stop offset=\"1\" stop-color=\"#ae20f2\"/></linearGradient><clipPath id=\"__ID__-ear-near-clip\"><path d=\"M 235 0 H 590 L 692 605 L 351 615 L 235 480 Z\"/></clipPath><clipPath id=\"__ID__-ear-far-clip\"><path d=\"M 819 240 L 957 130 L 1035 195 L 1035 456 L 950 456 L 863 388 Z\"/></clipPath><linearGradient id=\"__ID__-near-mask\" x1=\"0\" y1=\"430\" x2=\"0\" y2=\"610\" gradientUnits=\"userSpaceOnUse\"><stop stop-color=\"black\"/><stop offset=\"1\" stop-color=\"white\"/></linearGradient><linearGradient id=\"__ID__-far-mask\" x1=\"0\" y1=\"260\" x2=\"0\" y2=\"420\" gradientUnits=\"userSpaceOnUse\"><stop stop-color=\"black\"/><stop offset=\"1\" stop-color=\"white\"/></linearGradient><mask id=\"__ID__-head-mask\"><rect width=\"1280\" height=\"1280\" fill=\"white\"/><path d=\"M 235 0 H 590 L 692 605 L 351 615 L 235 480 Z\" fill=\"url(#__ID__-near-mask)\"/><path d=\"M 819 240 L 957 130 L 1035 195 L 1035 456 L 950 456 L 863 388 Z\" fill=\"url(#__ID__-far-mask)\"/></mask><clipPath id=\"__ID__-paw-left-clip\"><rect width=\"900\" height=\"900\"/></clipPath><clipPath id=\"__ID__-paw-right-clip\"><rect x=\"900\" width=\"900\" height=\"900\"/></clipPath></defs><g class=\"motion\"><g class=\"ear-far\"><use href=\"#__ID__-head-texture\" clip-path=\"url(#__ID__-ear-far-clip)\"/></g><g class=\"ear-near\"><use href=\"#__ID__-head-texture\" clip-path=\"url(#__ID__-ear-near-clip)\"/></g><use href=\"#__ID__-head-texture\" mask=\"url(#__ID__-head-mask)\"/><g class=\"face\" fill=\"url(#__ID__-led)\" filter=\"url(#__ID__-led-glow)\"><ellipse class=\"blush-haze\" cx=\"870\" cy=\"857\" rx=\"68\" ry=\"28\" fill=\"#d450f0\" opacity=\"0\"/><path class=\"brow\" fill=\"none\" stroke=\"url(#__ID__-led)\" stroke-width=\"8\" stroke-linecap=\"round\"/><path class=\"eye\"/><path class=\"mouth-fill\" transform=\"translate(55 18)\" opacity=\"0\"/><path class=\"mouth\" transform=\"translate(55 18)\" fill=\"none\" stroke=\"url(#__ID__-led)\" stroke-width=\"11\" stroke-linecap=\"round\" stroke-linejoin=\"round\"/><path class=\"cheeks\" d=\"M 867 836 l 5 25 M 887 844 l 5 25 M 907 852 l 5 25\" fill=\"none\" stroke=\"#f79df6\" stroke-width=\"6\" stroke-linecap=\"round\" opacity=\"0\"/><path class=\"tear\" d=\"M 837 837 C 830 850 824 858 829 865 C 839 878 856 865 848 852 Z\" opacity=\"0\"/><g class=\"flushed\" opacity=\"0\"><path d=\"M985 801 Q1004 825 1040 840 Q980 843 985 801Z\" fill=\"#ffb5ec\"/><path class=\"heart-0\" d=\"M0 29 C-8 20 -36 2 -32 -16 C-29 -32 -9 -34 0 -19 C10 -34 30 -32 32 -16 C36 2 8 20 0 29Z\" stroke=\"#ffe0fc\" stroke-width=\"5\" fill=\"#ff72c6\"/><path class=\"heart-1\" d=\"M0 29 C-8 20 -36 2 -32 -16 C-29 -32 -9 -34 0 -19 C10 -34 30 -32 32 -16 C36 2 8 20 0 29Z\" stroke=\"#ffe0fc\" stroke-width=\"5\" fill=\"#c979ff\"/><path class=\"heart-2\" d=\"M0 29 C-8 20 -36 2 -32 -16 C-29 -32 -9 -34 0 -19 C10 -34 30 -32 32 -16 C36 2 8 20 0 29Z\" stroke=\"#ffe0fc\" stroke-width=\"5\" fill=\"#ff609c\"/><path class=\"heart-3\" d=\"M0 29 C-8 20 -36 2 -32 -16 C-29 -32 -9 -34 0 -19 C10 -34 30 -32 32 -16 C36 2 8 20 0 29Z\" stroke=\"#ffe0fc\" stroke-width=\"5\" fill=\"#e473ff\"/><path class=\"heart-4\" d=\"M0 29 C-8 20 -36 2 -32 -16 C-29 -32 -9 -34 0 -19 C10 -34 30 -32 32 -16 C36 2 8 20 0 29Z\" stroke=\"#ffe0fc\" stroke-width=\"5\" fill=\"#fc7cbd\"/><path class=\"heart-5\" d=\"M0 29 C-8 20 -36 2 -32 -16 C-29 -32 -9 -34 0 -19 C10 -34 30 -32 32 -16 C36 2 8 20 0 29Z\" stroke=\"#ffe0fc\" stroke-width=\"5\" fill=\"#da71ff\"/></g><g class=\"anger-mark\" opacity=\"0\" fill=\"none\" stroke-linecap=\"round\" stroke-linejoin=\"round\"><path d=\"M -43 -13 C -18 -13 -13 -18 -13 -43 M 13 -43 C 13 -18 18 -13 43 -13 M 43 13 C 18 13 13 18 13 43 M -13 43 C -13 18 -18 13 -43 13\" stroke=\"#241020\" stroke-width=\"19\"/><path d=\"M -43 -13 C -18 -13 -13 -18 -13 -43 M 13 -43 C 13 -18 18 -13 43 -13 M 43 13 C 18 13 13 18 13 43 M -13 43 C -13 18 -18 13 -43 13\" stroke=\"#ff586c\" stroke-width=\"11\"/></g></g><!--overload--><g class=\"display-labels\" fill=\"url(#__ID__-led)\" filter=\"url(#__ID__-led-glow)\"><g class=\"display-plane\" transform=\"translate(831 838) rotate(29) skewX(-8)\"><g class=\"display-yes\" opacity=\"0\"><text x=\"0\" y=\"0\" text-anchor=\"middle\" dominant-baseline=\"central\" font-family=\"Consolas,Menlo,monospace\" font-size=\"138\" font-weight=\"800\" textLength=\"290\" lengthAdjust=\"spacingAndGlyphs\">YES</text></g><g class=\"display-no\" opacity=\"0\"><text x=\"0\" y=\"0\" text-anchor=\"middle\" dominant-baseline=\"central\" font-family=\"Consolas,Menlo,monospace\" font-size=\"138\" font-weight=\"800\" textLength=\"245\" lengthAdjust=\"spacingAndGlyphs\">NO</text></g><g class=\"display-wtf\" opacity=\"0\"><text x=\"0\" y=\"0\" text-anchor=\"middle\" dominant-baseline=\"central\" font-family=\"Consolas,Menlo,monospace\" font-size=\"138\" font-weight=\"800\" textLength=\"290\" lengthAdjust=\"spacingAndGlyphs\">WTF</text></g></g></g><g class=\"paws\" opacity=\"0\"><g transform=\"translate(350 1020) scale(.47)\"><g class=\"paw-left\"><use href=\"#__ID__-paws-texture\" clip-path=\"url(#__ID__-paw-left-clip)\"/></g><g class=\"paw-right\"><use href=\"#__ID__-paws-texture\" clip-path=\"url(#__ID__-paw-right-clip)\"/></g></g></g></g></svg>";
  class Rig{
    constructor(el,index){this.el=el;this.key=el.dataset.emotion;this.index=index;this.from=states[this.key].pose;this.to=this.from;this.started=-1000;this.duration=0;this.forced=null;this.nodes={};for(const key of ['overload','spinner','glitch','progress','steam-r','steam-l','flushed','heart-0','heart-1','heart-2','heart-3','heart-4','heart-5','motion','ear-near','ear-far','eye','mouth','mouth-fill','brow','blush-haze','cheeks','tear','paws','paw-left','paw-right','anger-mark','face','display-plane','display-yes','display-no','display-wtf'])this.nodes[key]=el.querySelector('.'+key);this.nodes.faceImage=el.querySelector('image[data-src]');this.render(0);}
    current(t){return blendPose(this.from,this.to,this.duration?ease((t-this.started)/this.duration):1);}
    set(key,t){this.from=this.current(t);this.to=states[key].pose;this.key=key;this.started=t;this.duration=paused||reduced.matches?0:780;this.el.dataset.emotion=key;this.el.setAttribute('aria-label','Дельта — '+states[key].name.toLowerCase());}
    blink(t,duration){if(this.to.blink>.5)this.forced={start:t,duration};}
    render(t,override){const p=this.current(t);const seconds=reduced.matches?0:t/1000;const phase=seconds+this.index*.43;const wobble=Math.sin(phase*1.35);const laugh=p.laugh*Math.sin(seconds*15);const nod=p.yes*(1-Math.cos(seconds*2.7))*.5;const refusal=p.no*Math.sin(seconds*3.1);const puzzled=p.wtf*Math.sin(seconds*1.6);const angle=p.tilt+wobble*.5*p.motion+laugh*.75+nod*1.3+refusal*2+puzzled*.8;const bob=p.y-Math.sin(phase*1.35)*5*p.motion-Math.abs(laugh)*5+nod*12;
      this.nodes.motion.setAttribute('transform',`translate(${refusal*5} ${bob}) rotate(${angle} 670 900)`);
      this.nodes.face.setAttribute('opacity',p.face);
      this.nodes.overload.setAttribute('opacity',p.overload);
      if(p.overload>0){
        const loop=seconds*Math.PI/2;
        this.nodes.spinner.setAttribute('transform',`rotate(${seconds*360})`);
        this.nodes.progress.setAttribute('width',30+84*(.5+.5*Math.sin(loop)));
        this.nodes.glitch.setAttribute('opacity',reduced.matches?0:.4*Math.pow(Math.max(0,Math.sin(loop*4)),10));
        for(const [key,x,y,side] of [['steam-r',1030,676,1],['steam-l',226,775,-1]]){
          const t=reduced.matches ? .52:(seconds*.5+(side===1 ? .2 : .7))%1;
          const puff=this.nodes[key];
          puff.setAttribute('opacity',.78*Math.sin(t*Math.PI));
          puff.setAttribute('transform',`translate(${x+side*64*t} ${y-145*t}) scale(${side*(.4+t*.6)} ${.4+t*.6})`);
        }
      }
      const pulse=1+Math.sin(seconds*3.2)*.055;
      this.nodes['anger-mark'].setAttribute('opacity',p.anger);
      this.nodes['anger-mark'].setAttribute('transform',`translate(548 505) rotate(-8) scale(${pulse*1.3})`);
      const light=.94+.06*Math.sin(seconds*2.5);
      for(const word of ['yes','no','wtf'])this.nodes['display-'+word].setAttribute('opacity',p[word]*light);
      this.nodes['display-plane'].setAttribute('transform',`translate(831 838) rotate(29) skewX(-8)`);
      const twitch=seconds%6.8;const earFlick=twitch>4.5&&twitch<5.2?Math.sin((twitch-4.5)/.7*Math.PI*2)*.9:0;
      this.nodes['ear-near'].setAttribute('transform',`rotate(${p.near+earFlick+p.laugh*Math.sin(seconds*6)*.5} 540 592)`);
      this.nodes['ear-far'].setAttribute('transform',`rotate(${p.far-earFlick*.65} 931 451)`);
      let closing=0;const cfg=settings[this.key];if(!reduced.matches&&cfg){const moment=(t+this.index*330)%cfg[0];closing=blinkEnvelope(moment-cfg[1],cfg[2]);if(this.key==='curious')closing=Math.max(closing,blinkEnvelope(moment-cfg[1]-380,230));}
      if(this.forced){const elapsed=t-this.forced.start;if(elapsed<=this.forced.duration)closing=blinkEnvelope(elapsed,this.forced.duration);else this.forced=null;}
      if(override!==undefined)closing=override;
      closing*=p.blink;
      const eye=mix(p.eye,p.closed,closing);this.nodes.eye.setAttribute('d',eyePath(eye));this.nodes.eye.dataset.closing=closing.toFixed(4);
      this.nodes.eye.setAttribute('transform',`translate(${Math.sin(phase*.9)*p.gaze*1.1} ${Math.cos(phase*.7)*p.gaze*.45})`);
      const mouth=p.mouth.map((v,i)=>i%2?v+p.laugh*Math.sin(seconds*15)*2.5:v);this.nodes.mouth.setAttribute('d',line(mouth));
      const opening=p.heat*(.58+.18*Math.sin(seconds*Math.PI))+p.laugh*(.8+.2*Math.sin(seconds*15));this.nodes['mouth-fill'].setAttribute('opacity',opening);
      const lower=[958,1005+opening*16,906,1038+opening*13,852,1018+opening*10,792,989,710,917,mouth[0],mouth[1]];
      this.nodes['mouth-fill'].setAttribute('d',line(mouth)+' C '+lower.slice(0,6).join(' ')+' C '+lower.slice(6).join(' ')+' Z');
      this.nodes.brow.setAttribute('d',`M ${p.brow[0]} ${p.brow[1]} Q ${p.brow.slice(2).join(' ')}`);this.nodes.brow.setAttribute('opacity',p.browOpacity);
      this.nodes['blush-haze'].setAttribute('opacity',p.blush*.16);this.nodes.cheeks.setAttribute('opacity',p.blush*.8);this.nodes.tear.setAttribute('opacity',p.tear*(.72+.28*Math.sin(seconds*1.2)));
      if(p.heat>0)this.nodes.eye.setAttribute('transform',`translate(770 757) scale(1 ${1-.19*p.heat*(1+Math.sin(seconds*Math.PI))}) translate(-770 -757)`);
      this.nodes.flushed.setAttribute('opacity',p.heat);
      if(p.heat>0){
        const hearts=[[1078,427,1.34,13],[1045,260,.76,22],[1190,728,.87,10],[1152,1092,1.14,16],[778,1224,1.32,-14],[674,857,.72,-16]];
        hearts.forEach(([x,y,size,angle],i)=>{
          const u=seconds*Math.PI+i*1.73;
          const h=this.nodes['heart-'+i];
          h.setAttribute('transform',`translate(${x+5*Math.cos(u)} ${y+13*Math.sin(u)}) rotate(${angle+Math.sin(u)*6}) scale(${size*(1+.11*Math.cos(2*u))})`);
          h.setAttribute('opacity',.89+.11*Math.sin(u));
        });
      }
      if(p.hands>0 && !this.nodes.faceImage.hasAttribute('href'))this.nodes.faceImage.setAttribute('href',this.nodes.faceImage.dataset.src);
      this.nodes.paws.setAttribute('opacity',p.hands);
      // Лапки плавно сходятся; короткие когти касаются только кончиками.
      const touch=(1-Math.cos(seconds*Math.PI*1.35))/2;const slide=touch*10;
      this.nodes['paw-left'].setAttribute('transform',`translate(${slide} ${Math.sin(seconds*2.7)*2})`);
      this.nodes['paw-right'].setAttribute('transform',`translate(${-slide} ${Math.sin(seconds*2.7+.3)*2})`);
    }
  }
  const button=document.querySelector('.delta-face');
  const dialog=document.querySelector('#delta-face-dialog');
  if(!button || !dialog)return;
  function mount(host,index){
    const markup=SVG_TEMPLATE.replace('<!--overload-->',OVERLOAD).replaceAll('__ID__','delta-face-'+index);
    const fragment=document.createRange().createContextualFragment(markup);
    host.replaceChildren(fragment);
    return new Rig(host.querySelector('svg'),index);
  }
  const headerRig=mount(button,1);
  const previewRig=mount(dialog.querySelector('.delta-face-stage'),2);
  let baseMood='calm',reactionTimer=null,raf=null,last=0,inViewport=true,previewAuto=true;
  const label=dialog.querySelector('.delta-face-label');
  function paint(){
    if(inViewport)headerRig.render(time);
    if(dialog.open)previewRig.render(time);
  }
  const active=()=>!document.hidden&&!reduced.matches&&(inViewport||dialog.open);
  function frame(now){
    raf=null;if(!active())return;
    time+=Math.min(now-last,80);last=now;paint();raf=requestAnimationFrame(frame);
  }
  function wake(){
    paint();
    if(active()&&raf===null){last=performance.now();raf=requestAnimationFrame(frame);}
    else if(!active()&&raf!==null){cancelAnimationFrame(raf);raf=null;}
  }
  function setPreview(key){
    previewRig.set(key,time);label.textContent=states[key].name;
    for(const choice of dialog.querySelectorAll('[data-face-emotion]'))choice.setAttribute('aria-pressed',String(choice.dataset.faceEmotion===key));
  }
  function show(key){
    if(headerRig.key!==key)headerRig.set(key,time);
    button.dataset.emotion=key;
    button.setAttribute('aria-label','Мимика Дельты: '+states[key].name+'. Открыть крупно');
    if(previewAuto)setPreview(key);
    wake();
  }
  const aliases={перегрузка:'overload',радость:'happy',интерес:'curious',любопытство:'curious',грусть:'sad',тревога:'sad',усталость:'sad',уверенность:'calm',спокойствие:'calm',раздражение:'annoyed',недовольство:'annoyed',гнев:'annoyed',возбуждение:'aroused',смущение:'shy',смех:'laugh'};
  function normalize(value){const key=String(value||'').trim().toLowerCase();return states[key]?key:aliases[key]||'calm';}
  function setMood(value){baseMood=normalize(value);if(reactionTimer===null)show(baseMood);}
  function react(value,duration=2300){
    const key=normalize(value);if(reactionTimer!==null)clearTimeout(reactionTimer);
    reactionTimer=setTimeout(()=>{reactionTimer=null;show(baseMood);},Math.max(300,Math.min(15000,duration)));
    show(key);
  }
  button.addEventListener('click',()=>{previewAuto=true;setPreview(headerRig.key);dialog.showModal();button.setAttribute('aria-expanded','true');wake();});
  dialog.querySelector('.delta-face-close').addEventListener('click',()=>dialog.close());
  dialog.addEventListener('click',event=>{if(event.target===dialog)dialog.close();});
  dialog.addEventListener('close',()=>{button.setAttribute('aria-expanded','false');wake();});
  dialog.querySelector('.delta-face-current').addEventListener('click',()=>{previewAuto=true;setPreview(headerRig.key);wake();});
  const choices=dialog.querySelector('.delta-face-choices');
  for(const [key,state] of Object.entries(states)){
    const choice=document.createElement('button');choice.type='button';choice.dataset.faceEmotion=key;choice.textContent=state.name;choice.setAttribute('aria-pressed','false');
    choice.addEventListener('click',()=>{previewAuto=false;setPreview(key);wake();});choices.append(choice);
  }
  document.addEventListener('visibilitychange',wake);
  reduced.addEventListener('change',()=>{for(const rig of [headerRig,previewRig]){rig.from=rig.to;rig.duration=0;}wake();});
  if('IntersectionObserver' in window)new IntersectionObserver(entries=>{inViewport=entries[0].isIntersecting;wake();}).observe(button);
  window.DeltaFace=Object.freeze({setMood,react});
  show(baseMood);
})();
