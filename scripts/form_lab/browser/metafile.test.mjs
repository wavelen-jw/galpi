import test from "node:test";
import assert from "node:assert/strict";
import {singleLines,wmfLayers} from "./metafile.ts";

function example(kind){
  const step=kind===90?4:8;
  const length=40+5*step;
  const bytes=Buffer.alloc(88+length+20);
  bytes.writeUInt32LE(1,0);
  bytes.writeUInt32LE(88,4);
  bytes.writeUInt32LE(0x464d4520,40);
  bytes.writeUInt32LE(bytes.length,48);
  bytes.writeUInt32LE(3,52);
  bytes.writeUInt32LE(kind,88);
  bytes.writeUInt32LE(length,92);
  bytes.writeUInt32LE(2,112);
  bytes.writeUInt32LE(5,116);
  bytes.writeUInt32LE(2,120);
  bytes.writeUInt32LE(3,124);
  for(let i=0;i<5*step;i++)bytes[128+i]=i;
  bytes.writeUInt32LE(14,88+length);
  bytes.writeUInt32LE(20,92+length);
  return bytes;
}

for(const kind of [7,90]){
  test("independent line groups "+kind,()=>{
    const input=example(kind);
    const result=Buffer.from(singleLines(input));
    const step=kind===90?4:8;
    const second=88+28+2*step;
    assert.deepEqual(input,example(kind));
    assert.equal(result.readUInt32LE(48),result.length);
    assert.equal(result.readUInt32LE(52),4);
    for(const offset of [88,second]){
      assert.equal(result.readUInt32LE(offset),kind===90?86:4);
      assert.equal(result.readUInt32LE(offset+24),offset===88?2:3);
    }
    assert.deepEqual(result.subarray(116,second),input.subarray(128,128+2*step));
    assert.deepEqual(result.subarray(second+28),input.subarray(128+2*step));
    assert.equal(singleLines(result),result);
  });
}

test("invalid group must not consume bytes from the next record",()=>{
  const input=example(90);
  input.writeUInt32LE(4,124);
  assert.throws(()=>singleLines(input),/editor_template/);
});

function wmf(...records){
  const data=Buffer.concat([Buffer.alloc(18),...records,Buffer.from([3,0,0,0,0,0])]);
  data.writeUInt16LE(9,2);
  data.writeUInt32LE(data.length/2,6);
  return data;
}
function record(kind,size){
  const bytes=Buffer.alloc(size);
  bytes.writeUInt32LE(size/2);
  bytes.writeUInt16LE(kind,4);
  return bytes;
}

test("paired source masks stay associated and standalone bitmaps are untouched",()=>{
  const source=record(0xb41,28),and=record(0xb41,28);
  source.writeUInt32LE(0xee0086,6);
  and.writeUInt32LE(0x8800c6,6);
  const svg='<svg><defs></defs><image id="m"></image><image id="c"></image></svg>';
  assert.match(wmfLayers(wmf(source,and),svg),/<mask .*<image id="m"><\/image><\/mask><g mask=.*<image id="c">/);
  assert.equal(wmfLayers(wmf(and,source),svg),svg);
  assert.equal(wmfLayers(wmf(and),svg),svg);
});

test("only repair split Korean glyphs matching actual double-byte advances",()=>{
  const label=record(0xa32,20);
  label.writeUInt16LE(2,10);
  label.set([0xb0,0xa1,40,0,0,0],14);
  const svg='<svg><defs></defs><text><tspan >°</tspan><tspan dx="12">¡</tspan></text></svg>';
  assert.match(wmfLayers(wmf(label),svg),/<text>가<\/text>/);
  label.writeUInt16LE(40,18);
  assert.equal(wmfLayers(wmf(label),svg),svg);
});

test("recognize an 8x8 stipple only between matching XOR operations",()=>{
  const xor=record(0x940,24);
  xor.writeUInt32LE(0x5a0049,6);
  xor.writeUInt16LE(10,16);
  xor.writeUInt16LE(20,18);
  const and=Buffer.from(xor);
  and.writeUInt32LE(0xa000c9,6);
  const brush=record(0x142,90);
  brush.writeUInt32LE(40,10);
  brush.writeUInt32LE(8,14);
  brush.writeUInt32LE(8,18);
  brush.writeUInt16LE(1,24);
  brush.writeUInt32LE(0xffffff,54);
  for(let i=58;i<90;i+=4)brush[i]=0xaa;
  const svg='<svg><defs></defs><rect fill="#000000" width="20" height="10" x="0" y="0"/></svg>';
  assert.match(wmfLayers(wmf(xor,brush,and,xor),svg),/fill-opacity="0.5"/);
  assert.equal(wmfLayers(wmf(brush,and,xor),svg),svg);
});
