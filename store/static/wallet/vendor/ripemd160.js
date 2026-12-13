// /static/js/vendor/ripemd160.js
// Minimal RIPEMD-160. Input: Uint8Array -> Output: Uint8Array(20).
function ROTL(x, n) { return (x << n) | (x >>> (32 - n)); }
function toUint32(x){ return x >>> 0; }
function readLE32(a, i){ return (a[i] | (a[i+1]<<8) | (a[i+2]<<16) | (a[i+3]<<24)) >>> 0; }
function toBytesLE32(x){ return [x&255,(x>>>8)&255,(x>>>16)&255,(x>>>24)&255]; }

const r1=[0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,7,4,13,1,10,6,15,3,12,0,9,5,2,14,11,8,3,10,14,4,9,15,8,1,2,7,0,6,13,11,5,12,1,9,11,10,0,8,12,4,13,3,7,15,14,5,6,2,4,0,5,9,7,12,2,10,14,1,3,8,11,6,15,13];
const r2=[5,14,7,0,9,2,11,4,13,6,15,8,1,10,3,12,6,11,3,7,0,13,5,10,14,15,8,12,4,9,1,2,15,5,1,3,7,14,6,9,11,8,12,2,10,0,4,13,8,6,4,1,3,11,15,0,5,12,2,13,9,7,10,14,12,15,10,4,1,5,8,7,6,2,13,14,0,3,9,11];
const s1=[11,14,15,12,5,8,7,9,11,13,14,15,6,7,9,8,7,6,8,13,11,9,7,15,7,12,15,9,11,7,13,12,11,13,6,7,14,9,13,15,14,8,13,6,5,12,7,5,11,12,14,15,14,15,9,8,9,14,5,6,8,6,5,12,9,15,5,11,6,8,13,12,5,12,13,14,11,8,5,6];
const s2=[8,9,9,11,13,15,15,5,7,7,8,11,14,14,12,6,9,13,15,7,12,8,9,11,7,7,12,7,6,15,13,11,9,7,15,11,8,6,6,14,12,13,5,14,13,13,7,5,15,5,8,11,14,14,6,14,6,9,12,9,12,5,15,8,8,5,12,9,12,5,14,6,8,13,6,5,15,13,11,11];

function f(j, x, y, z){
  if (j<=15) return x ^ y ^ z;
  if (j<=31) return (x & y) | (~x & z);
  if (j<=47) return (x | ~y) ^ z;
  if (j<=63) return (x & z) | (y & ~z);
  return x ^ (y | ~z);
}
function K1(j){ return j<=15?0: j<=31?0x5a827999: j<=47?0x6ed9eba1: j<=63?0x8f1bbcdc:0xa953fd4e; }
function K2(j){ return j<=15?0x50a28be6: j<=31?0x5c4dd124: j<=47?0x6d703ef3: j<=63?0x7a6d76e9:0; }

export function ripemd160(msg){
  const ml = msg.length;
  const withOne = new Uint8Array(ml+1); withOne.set(msg); withOne[ml]=0x80;
  let pad = 56 - (withOne.length % 64); if (pad < 0) pad += 64;
  const padded = new Uint8Array(withOne.length + pad + 8); padded.set(withOne);
  const bits = BigInt(ml) * 8n;
  const dv = new DataView(padded.buffer);
  dv.setUint32(padded.length-8, Number(bits & 0xffffffffn), true);
  dv.setUint32(padded.length-4, Number((bits>>32n) & 0xffffffffn), true);

  let h0=0x67452301, h1=0xefcdab89, h2=0x98badcfe, h3=0x10325476, h4=0xc3d2e1f0;
  for (let i=0;i<padded.length;i+=64){
    const X = new Array(16); for(let j=0;j<16;j++) X[j]=readLE32(padded, i+j*4);
    let al=h0, bl=h1, cl=h2, dl=h3, el=h4;
    let ar=h0, br=h1, cr=h2, dr=h3, er=h4;
    for(let j=0;j<80;j++){
      const tl = toUint32(ROTL(toUint32(al + f(j,bl,cl,dl) + X[r1[j]] + K1(j)), s1[j]) + el);
      al=el; el=dl; dl=ROTL(cl,10); cl=bl; bl=tl;
      const tr = toUint32(ROTL(toUint32(ar + f(79-j,br,cr,dr) + X[r2[j]] + K2(j)), s2[j]) + er);
      ar=er; er=dr; dr=ROTL(cr,10); cr=br; br=tr;
    }
    const t = toUint32(h1 + cl + dr);
    h1 = toUint32(h2 + dl + er);
    h2 = toUint32(h3 + el + ar);
    h3 = toUint32(h4 + al + br);
    h4 = toUint32(h0 + bl + cr);
    h0 = t;
  }
  const out=[...toBytesLE32(h0),...toBytesLE32(h1),...toBytesLE32(h2),...toBytesLE32(h3),...toBytesLE32(h4)];
  return new Uint8Array(out.slice(0,20));
}
