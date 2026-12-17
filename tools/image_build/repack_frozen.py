#!/usr/bin/env python3
"""Repack a newc initramfs into a verified frozen Image/firmware, not a kernel source rebuild.

All offsets/capacity are explicit, old component bytes and stored size must match.
No checkpoint, map or marker addresses from the old executable are reused.
"""
import argparse, hashlib, json, struct
from pathlib import Path

def sha(b): return hashlib.sha256(b).hexdigest()
def align(n,a=4): return (n+a-1)//a*a

def entries(data):
    pos=0
    while True:
        start=pos; head=data[pos:pos+110]
        if len(head)!=110 or head[:6]!=b'070701': raise ValueError('unsupported/truncated newc header')
        size=int(head[54:62],16); ns=int(head[94:102],16)
        name_end=pos+110+ns
        if ns<1 or name_end>len(data) or data[name_end-1]!=0: raise ValueError('invalid newc name')
        name=data[pos+110:name_end-1].decode()
        ds=align(name_end); end=ds+size; pos=align(end)
        if pos>len(data): raise ValueError('truncated newc body')
        yield name,head,data[name_end:ds],data[ds:end],data[end:pos],start,pos
        if name=='TRAILER!!!':
            if any(data[pos:]): raise ValueError('nonzero data after trailer')
            return

def replace_files(data,replacements):
    # Keep unchanged entries byte-for-byte, including metadata/device nodes.
    seen=set();out=bytearray()
    for name,head,npad,body,dpad,start,end in entries(data):
        if name not in replacements: out.extend(data[start:end]);continue
        seen.add(name);body=replacements[name]
        h=bytearray(head);h[54:62]=f'{len(body):08x}'.encode()
        out.extend(h);out.extend(name.encode()+b'\0');out.extend(npad);out.extend(body)
        out.extend(b'\0'*(align(len(body))-len(body)))
    if seen!=set(replacements):raise ValueError('replacement path missing in archive: '+str(set(replacements)-seen))
    out.extend(b'\0'*(align(len(out),512)-len(out)))
    return bytes(out)

def repack(old_kernel,old_cpio,old_firmware,new_cpio,capacity):
    off=old_kernel.find(old_cpio)
    if off<0 or old_kernel.find(old_cpio,off+1)>=0: raise ValueError('old initramfs must match uniquely')
    end=off+capacity
    if len(new_cpio)>capacity:raise ValueError('new initramfs exceeds reserved capacity')
    if end+8>len(old_kernel) or any(old_kernel[off+len(old_cpio):end]):raise ValueError('invalid/nonzero initramfs reservation')
    if struct.unpack_from('<Q',old_kernel,end)[0]!=len(old_cpio):raise ValueError('stored initramfs size mismatch')
    ko=old_firmware.find(old_kernel)
    if ko<0 or old_firmware.find(old_kernel,ko+1)>=0:raise ValueError('old kernel must match firmware uniquely')
    kernel=bytearray(old_kernel);kernel[off:end]=new_cpio+b'\0'*(capacity-len(new_cpio));struct.pack_into('<Q',kernel,end,len(new_cpio))
    fw=bytearray(old_firmware);fw[ko:ko+len(kernel)]=kernel
    assert kernel[:off]==old_kernel[:off] and kernel[end+8:]==old_kernel[end+8:]
    assert fw[:ko]==old_firmware[:ko] and fw[ko+len(kernel):]==old_firmware[ko+len(kernel):]
    return bytes(kernel),bytes(fw),{'initramfs_offset':hex(off),'initramfs_capacity':capacity,'size_field_offset':hex(end),'kernel_firmware_offset':hex(ko)}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for key in ['old-kernel','old-rootfs','old-firmware','binary','output']:p.add_argument('--'+key,type=Path,required=True)
    p.add_argument('--workload',choices=['fft','fmm'],required=True);p.add_argument('--capacity',type=int,required=True);p.add_argument('--fft-self-test',action='store_true')
    a=p.parse_args();old=a.old_rootfs.read_bytes();repl={'bin/'+a.workload:a.binary.read_bytes()}
    if a.fft_self_test:
        if a.workload!='fft':p.error('self test switch is FFT only')
        repl['etc/splash2.conf']=b'fft\n-\n-m16\n-p2\n-t\n'
    cp=replace_files(old,repl);k,fw,layout=repack(a.old_kernel.read_bytes(),old,a.old_firmware.read_bytes(),cp,a.capacity)
    a.output.mkdir(parents=True,exist_ok=False)
    for name,data in [('rootfs.cpio',cp),('kernel.Image',k),('firmware.bin',fw)]: (a.output/name).write_bytes(data)
    meta={'scope':'remote-rebuilt application + frozen kernel/boot firmware/rootfs launcher; NOT full source kernel rebuild','workload':a.workload,'fft_self_test':a.fft_self_test,'layout':layout,'inputs':{str(f):sha(f.read_bytes()) for f in [a.old_kernel,a.old_rootfs,a.old_firmware,a.binary]},'outputs':{name:sha((a.output/name).read_bytes()) for name in ['rootfs.cpio','kernel.Image','firmware.bin']},'new_binary_sha256':sha(a.binary.read_bytes()),'old_maps_and_checkpoints_reused':False}
    (a.output/'image.json').write_text(json.dumps(meta,indent=2)+'\n');print(json.dumps(meta,indent=2))
if __name__=='__main__':main()
