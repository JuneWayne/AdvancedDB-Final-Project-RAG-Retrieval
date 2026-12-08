// Keep the map coordinates fixed while a question moves through retrieval and reranking.
const mapBounds = new WeakMap();
function drawMap(map, query, searched = [], nearest = [], frame = {}) {
    const svg = get("map");
    if (!mapBounds.has(map)) {
        const points = map.centers.concat(map.members).map(row => row.xy);
        const xs = points.map(p => p[0]), ys = points.map(p => p[1]);
        const xmin = Math.min(...xs), xmax = Math.max(...xs);
        const ymin = Math.min(...ys), ymax = Math.max(...ys);
        mapBounds.set(map, {scale:Math.min(356 / (xmax-xmin || 1), 210 / (ymax-ymin || 1)),
            cx:(xmin+xmax)/2, cy:(ymin+ymax)/2});
    }
    const {scale,cx,cy} = mapBounds.get(map);
    const x = p => 210 + (p[0]-cx)*scale, y = p => 130 - (p[1]-cy)*scale;
    const selected = new Set(searched), comparing = new Set(frame.batch);
    const hits = frame.hits || [], active = new Set(frame.active);
    const top = new Set(nearest.slice(0,12).map(row=>row.cluster_id));
    for (const id of selected) top.add(id);
    const context = new Set(top);
    if (!context.size) map.centers.forEach((c,i)=>{
        if (i % Math.ceil(map.centers.length/12) === 0) context.add(c.cluster_id);
    });
    const nodes = [];
    const at = (row,r,cls,attrs={},label) => svgNode("circle", {
        cx:x(row.xy),cy:y(row.xy),r,class:cls,...attrs
    },label);
    const label = (xy,offset,text) => {
        const n=svgNode("text",{x:x(xy)+offset,y:y(xy)-offset}); n.textContent=text; return n;
    };
    const focusIds = new Set(hits.map(row=>row.passage_id));
    for (const row of map.members) {
        if (context.has(row.cluster_id) && !focusIds.has(row.passage_id))
            nodes.push(at(row,2.4,"member",{},passageName(row)));
    }
    for (const row of map.centers) {
        const id=row.cluster_id;
        if (!selected.has(id)) {
            nodes.push(at(row,comparing.has(id)?3.1:1.5,comparing.has(id)?"center-comparing":"center-idle",{},"Cluster "+id));
            continue;
        }
        const xx=x(row.xy), yy=y(row.xy);
        if(query) nodes.push(svgNode("line",{x1:x(query),y1:y(query),x2:xx,y2:yy,class:"probe"}));
        nodes.push(svgNode("path",{d:`M${xx} ${yy-6}l6 6 -6 6 -6 -6z`,class:"centroid active"},"Cluster "+id));
        nodes.push(label(row.xy,7,id));
    }
    // Draw the actual returned IDs over the background sample, with the leading ranks on top.
    for (let i=hits.length-1;i>=0;i--) {
        const row=hits[i], final=frame.kind==="final";
        const current=active.has(row.passage_id);
        const cls=final?"returned":current?"just-selected":frame.scored?.has(row.passage_id)?"bge-scored":"candidate";
        const name=passageName(row)+(final?" · Rank "+(i+1):"");
        nodes.push(at(row,final?5.3:current?4.6:3.1,"map-hit "+cls,
            {"data-passage":row.passage_id,"data-rank":final?i+1:""},name));
        const rank=final?i+1:(frame.best || []).indexOf(row.passage_id)+1;
        if(rank) {
            nodes.push(at(row,7.5,"rank-ring"));
            nodes.push(label(row.xy,8,rank));
        }
    }
    if(query) {
        const xx=x(query), yy=y(query);
        nodes.push(svgNode("path",{d:`M${xx-6} ${yy}h12 M${xx} ${yy-6}v12`,class:"query"},"Query"));
    }
    svg.replaceChildren(...nodes);
}

function showClusterScores(selection) {
    if(!selection)return;
    const scores=new Map(selection.neighbors.map(c=>[c.cluster_id,c.cosine_similarity]));
    get("cluster-scores").textContent=(selection.confirmed?"Identified clusters: ":"Nearest by cosine similarity · ")+
        selection.selected.map(id=>"Cluster "+id+" ("+number(scores.get(id))+")").join(" · ");
    get("cluster-scores").hidden=false;
}

function mapPlayback(current) {
    let events=[], points=new Map(), consumed=0, running=false;
    let map, query, selection, hits=[], leaders=[], scored=new Set();
    const reduced=matchMedia("(prefers-reduced-motion: reduce)");
    async function play() {
        running=true;
        try {
            while(current() && consumed<events.length) {
                const e=events[consumed++];
                let caption;
                if(e.kind==="centers") {
                    leaders=e.leaders;
                    caption=e.count+" of "+map.centers.length+" centers compared · nearest so far: "+leaders.join(", ");
                } else {
                    leaders=selection?.selected || leaders;
                    if(e.kind==="bge") {
                        e.ids.forEach(id=>scored.add(id));
                        caption="BGE scored "+e.count+" of "+e.total+" passages · rings show the leading pages";
                    } else {
                        hits=e.ids.map(id=>points.get(id)).filter(Boolean);
                        caption={cosine:"Cosine selected "+hits.length+" passages",
                            fusion:"Reciprocal rank fusion selected "+hits.length+" passages",
                            shortlist:hits.length+" passages to rerank",
                            final:hits.length+" pages selected · numbers show the final rank"}[e.kind];
                    }
                    showClusterScores(selection);
                }
                drawMap(map,query,leaders,selection?.neighbors,{kind:e.kind,batch:e.batch,
                    hits,active:e.kind==="bge"?e.ids:[],best:e.leaders,scored});
                get("map-stage").textContent=caption;
                get("map").dataset.stage=e.kind;
                // A poll can contain several completed batches. Show their recorded order.
                if(!reduced.matches && consumed<events.length)await delay(events.length-consumed>6?75:145);
            }
        } finally {running=false;}
    }
    return {
        receive(job) {
            if(!job.map_events)return;
            events=job.map_events;
            points=new Map(job.map_points.map(row=>[row.passage_id,row]));
        },
        draw(index,xy,choice) {
            map=index;query=xy;selection=choice;
            if(!events.length)return false;
            if(!running && consumed<events.length)play();
            return true;
        }
    };
}

const mapCamera={x:0,y:0,zoom:1};
function updateMapCamera() {
    const {x,y,zoom}=mapCamera;
    const svg=document.getElementById("map");
    svg.setAttribute("viewBox",[x,y,420/zoom,260/zoom].join(" "));
    // Keep individual points readable as their projected positions move farther apart.
    svg.style.setProperty("--marker-scale",1/zoom);
    document.getElementById("zoom-in").disabled=zoom>=12;
    document.getElementById("zoom-out").disabled=zoom<=1;
}
function resetMapCamera() {
    Object.assign(mapCamera,{x:0,y:0,zoom:1});
    updateMapCamera();
}
function zoomMap(factor,anchor) {
    const c=mapCamera, prev=c.zoom;
    const pt=anchor || {x:c.x+210/prev,y:c.y+130/prev};
    c.zoom=Math.max(1,Math.min(12,prev*factor));
    c.x=pt.x-(pt.x-c.x)*prev/c.zoom;c.y=pt.y-(pt.y-c.y)*prev/c.zoom;
    if(c.zoom===1)resetMapCamera();else updateMapCamera();
}
function bindMapCamera() {
    const svg=document.getElementById("map");
    const position=e=>new DOMPoint(e.clientX,e.clientY).matrixTransform(svg.getScreenCTM().inverse());
    document.getElementById("zoom-in").onclick=()=>zoomMap(1.5);
    document.getElementById("zoom-out").onclick=()=>zoomMap(1/1.5);
    document.getElementById("zoom-reset").onclick=resetMapCamera;
    svg.addEventListener("wheel",e=>{
        e.preventDefault();zoomMap(e.deltaY<0?1.2:1/1.2,position(e));
    },{passive:false});
    svg.addEventListener("dblclick",e=>{
        const p=position(e);
        zoomMap(2,p);
        mapCamera.x=p.x-210/mapCamera.zoom;mapCamera.y=p.y-130/mapCamera.zoom;
        updateMapCamera();
    });
    let drag;
    svg.addEventListener("pointerdown",e=>{
        if(e.button!==0 || drag)return;
        drag={id:e.pointerId,at:position(e)};
        svg.setPointerCapture(e.pointerId);
    });
    svg.addEventListener("pointermove",e=>{
        if(drag?.id!==e.pointerId)return;
        const p=position(e);mapCamera.x+=drag.at.x-p.x;mapCamera.y+=drag.at.y-p.y;updateMapCamera();
    });
    svg.addEventListener("lostpointercapture",()=>{drag=null;});
    svg.addEventListener("keydown",e=>{
        if(["+","=","-","Home","ArrowLeft","ArrowRight","ArrowUp","ArrowDown"].includes(e.key))e.preventDefault();
        else return;
        if(e.key==="Home")return resetMapCamera();
        if(e.key==="+" || e.key==="=" || e.key==="-")return zoomMap(e.key==="-"?1/1.5:1.5);
        const step=35/mapCamera.zoom;
        mapCamera.x+=({ArrowLeft:-step,ArrowRight:step}[e.key]||0);
        mapCamera.y+=({ArrowUp:-step,ArrowDown:step}[e.key]||0);updateMapCamera();
    });
    resetMapCamera();
}
bindMapCamera();
