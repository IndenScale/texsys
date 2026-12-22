/* Scene points, colour, picking ID and installation day come from the published USD. */
"use strict";
window.createRenderer = function createRenderer(mesh) {
  const surface = document.createElement("canvas");
  const gl = surface.getContext("webgl2", {
    alpha: true,
    antialias: true,
    preserveDrawingBuffer: true,
  });
  if (!gl) return null;
  const items = mesh.objects.map(([id, guid, activity, layer, day], index) => ({
    id,
    guid,
    activity,
    layer,
    day,
    index: index + 1,
  }));
  const program = gl.createProgram();
  function shader(type, source) {
    const part = gl.createShader(type);
    gl.shaderSource(part, source);
    gl.compileShader(part);
    if (!gl.getShaderParameter(part, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(part));
    gl.attachShader(program, part);
    gl.deleteShader(part);
  }
  shader(
    gl.VERTEX_SHADER,
    `#version 300 es
    layout(location=0) in vec3 position;
    layout(location=1) in vec3 color;
    layout(location=2) in float kind;
    layout(location=3) in vec2 installation;
    uniform vec3 focus;
    uniform vec2 site;
    uniform vec4 camera;
    uniform vec4 scale;
    uniform vec3 layers[12];
    uniform int day, hidden, pass;
    out vec3 world, base, shadow;
    flat out int objectId;
    flat out int layer;
    void main(){
      objectId=int(installation.y);
      layer=int(kind);
      if(int(installation.x)>day || ((1<<layer)&hidden)!=0){
        gl_Position=vec4(3.,3.,3.,1.);
        return;
      }
      world=position;
      vec3 p=position-focus;
      vec3 q=vec3(camera.x*p.x-camera.y*p.y, camera.y*p.x+camera.x*p.y, p.z);
      vec3 view=vec3(q.x,q.y*camera.w+q.z*camera.z,q.y*camera.z-q.z*camera.w);
      vec3 sun=vec3((position.xy+position.z*vec2(.51,-.64)-site)/vec2(54.,41.),-position.z*.035);
      shadow=sun*.5+.5;
      base=mix(color,layers[layer],layer==11 ? .12 : (layer==10 ? .93 : .68));
      gl_Position=pass==0 ? vec4(sun,1.) : vec4(view.xy*scale.xy+scale.zw,view.z/160.,1.);
    }`,
  );
  shader(
    gl.FRAGMENT_SHADER,
    `#version 300 es
    precision highp float;
    precision highp int;
    in vec3 world,base,shadow;
    flat in int objectId;
    flat in int layer;
    uniform int pass, selected;
    uniform sampler2D depthMap;
    uniform float dark;
    out vec4 frag;
    void main(){
      if(pass==0){frag=vec4(1.);return;}
      if(pass==3){frag=vec4(float(objectId&255)/255.,float(objectId>>8)/255.,0.,1.);return;}
      if(pass==2){
        frag=objectId==selected?vec4(1.,.94,.6,1.):vec4(.035,.098,.16,.26);
        return;
      }
      vec3 normal=normalize(cross(dFdx(world),dFdy(world)));
      float sun=max(0.,dot(normal,normalize(vec3(-.51,.64,1.))));
      float light=0.;
      for(int j=-1;j<=1;j++)for(int i=-1;i<=1;i++){
        float depth=texture(depthMap,shadow.xy+vec2(float(i),float(j))/1536.).r;
        light+=step(shadow.z-.00155,depth)/9.;
      }
      vec3 col=base*(.76+.19*normal.z+.31*sun*light+.08*dark);
      col=mix(col,col*vec3(.72,.79,.88),1.-light);
      if(layer==10){
        vec2 grid=abs(fract(world.xy/4.-.5)-.5)/max(fwidth(world.xy/4.),vec2(.0001));
        col=mix(col,col*vec3(.83,.89,.92),1.-min(min(grid.x,grid.y),1.));
      }
      if(objectId==selected) col=vec3(1.,.52,.12)*(.84+.23*sun);
      frag=vec4(col,1.);
    }`,
  );
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS))
    throw new Error(gl.getProgramInfoLog(program));
  gl.useProgram(program);
  const loc = Object.fromEntries(
    [
      "focus",
      "site",
      "scale",
      "camera",
      "day",
      "hidden",
      "pass",
      "selected",
      "dark",
      "layers[0]",
    ].map((k) => [k, gl.getUniformLocation(program, k)]),
  );
  function buffer(payload, target) {
    const bytes = Uint8Array.from(atob(payload), (x) => x.charCodeAt(0));
    const b = gl.createBuffer();
    gl.bindBuffer(target, b);
    gl.bufferData(target, bytes, gl.STATIC_DRAW);
    return { b, count: bytes.length / 4 };
  }
  buffer(mesh.vertex, gl.ARRAY_BUFFER);
  const triangles = buffer(mesh.triangles, gl.ELEMENT_ARRAY_BUFFER);
  const edges = buffer(mesh.edges, gl.ELEMENT_ARRAY_BUFFER);
  [
    [3, gl.FLOAT, false, 0],
    [3, gl.UNSIGNED_BYTE, true, 12],
    [1, gl.UNSIGNED_BYTE, false, 15],
    [2, gl.UNSIGNED_SHORT, false, 16],
  ].forEach(([n, type, norm, offset], i) => {
    gl.enableVertexAttribArray(i);
    gl.vertexAttribPointer(i, n, type, norm, 20, offset);
  });
  const depth = gl.createTexture();
  gl.bindTexture(gl.TEXTURE_2D, depth);
  gl.texImage2D(
    gl.TEXTURE_2D,
    0,
    gl.DEPTH_COMPONENT24,
    1536,
    1536,
    0,
    gl.DEPTH_COMPONENT,
    gl.UNSIGNED_INT,
    null,
  );
  for (const k of [gl.TEXTURE_MIN_FILTER, gl.TEXTURE_MAG_FILTER])
    gl.texParameteri(gl.TEXTURE_2D, k, gl.NEAREST);
  for (const k of [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T])
    gl.texParameteri(gl.TEXTURE_2D, k, gl.CLAMP_TO_EDGE);
  const frame = gl.createFramebuffer();
  gl.bindFramebuffer(gl.FRAMEBUFFER, frame);
  gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.TEXTURE_2D, depth, 0);
  gl.drawBuffers([gl.NONE]);
  gl.readBuffer(gl.NONE);
  if (gl.checkFramebufferStatus(gl.FRAMEBUFFER) !== gl.FRAMEBUFFER_COMPLETE)
    throw new Error("模型深度缓冲不可用");
  gl.bindFramebuffer(gl.FRAMEBUFFER, null);
  gl.enable(gl.DEPTH_TEST);
  gl.disable(gl.DITHER);
  function issue(pass, set, mode) {
    gl.uniform1i(loc.pass, pass);
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, set.b);
    gl.drawElements(mode, set.count, gl.UNSIGNED_INT, 0);
  }
  let cached = "";
  function draw(state) {
    const { ctx, w, h, pan, hidden, selected, day, center, scale, rotation, mid, colors, dark } =
      state;
    if (surface.width !== ctx.canvas.width || surface.height !== ctx.canvas.height) {
      surface.width = ctx.canvas.width;
      surface.height = ctx.canvas.height;
    }
    const mask = mesh.layers.reduce((m, v, i) => (hidden.has(v) ? m | (1 << i) : m), 0);
    const active =
      selected?.index ??
      (selected?.guid
        ? items.find((x) => x.guid === selected.guid && x.layer === selected.layer)?.index
        : 0);
    gl.uniform1i(loc.day, day);
    gl.uniform1i(loc.hidden, mask);
    gl.uniform1i(loc.selected, active || 0);
    gl.uniform1f(loc.dark, dark ? 1 : 0);
    gl.uniform3fv(
      loc["layers[0]"],
      mesh.layers.flatMap((k) =>
        [1, 3, 5].map((i) => parseInt(colors(k).slice(i, i + 2), 16) / 255),
      ),
    );
    gl.uniform2fv(loc.site, mid);
    gl.uniform3fv(loc.focus, center || [...mid, 2]);
    gl.uniform4fv(loc.camera, rotation);
    gl.uniform4f(loc.scale, (2 * scale) / w, (2 * scale) / h, (2 * pan[0]) / w, (-2 * pan[1]) / h);
    const key = day + "/" + mask;
    if (cached !== key) {
      gl.bindTexture(gl.TEXTURE_2D, null);
      gl.bindFramebuffer(gl.FRAMEBUFFER, frame);
      gl.viewport(0, 0, 1536, 1536);
      gl.clear(gl.DEPTH_BUFFER_BIT);
      issue(0, triangles, gl.TRIANGLES);
      gl.bindFramebuffer(gl.FRAMEBUFFER, null);
      gl.bindTexture(gl.TEXTURE_2D, depth);
      cached = key;
    }
    gl.viewport(0, 0, surface.width, surface.height);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    gl.enable(gl.POLYGON_OFFSET_FILL);
    gl.polygonOffset(1, 1);
    issue(1, triangles, gl.TRIANGLES);
    gl.disable(gl.POLYGON_OFFSET_FILL);
    gl.enable(gl.BLEND);
    gl.blendFuncSeparate(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA, gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    gl.depthMask(false);
    issue(2, edges, gl.LINES);
    gl.depthMask(true);
    gl.disable(gl.BLEND);
    ctx.drawImage(surface, 0, 0, w, h);
    return items.filter((o) => day >= o.day && !hidden.has(o.layer)).length;
  }
  function pick(x, y) {
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    issue(3, triangles, gl.TRIANGLES);
    const pixel = new Uint8Array(4);
    gl.readPixels(
      Math.floor(x * surface.width),
      surface.height - 1 - Math.floor(y * surface.height),
      1,
      1,
      gl.RGBA,
      gl.UNSIGNED_BYTE,
      pixel,
    );
    return pixel[3] ? items[pixel[0] + 256 * pixel[1] - 1] : null;
  }
  return { draw, pick };
};
