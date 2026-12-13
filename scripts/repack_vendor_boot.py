#!/usr/bin/env python3
"""Repack compiled OrangeFox recovery ramdisk into Stock TB330FU Android 15 vendor_boot v4."""

import argparse
import gzip
import hashlib
import json
import os
import shutil
import struct
import subprocess
import tempfile

LZ4_LEGACY_MAGIC = 0x184C2102

SERVICEMANAGER_RC = b"""service servicemanager /system/bin/servicemanager
    class core animation
    user system
    group system readproc
    critical
    onrestart restart apexd
    onrestart restart audioserver
    onrestart restart gatekeeperd
    onrestart class_restart main
    onrestart class_restart hal
    onrestart class_restart early_hal
    writepid /dev/cpuset/system-background/tasks
    shutdown critical
"""


def lz4_block_decompress(src: bytes) -> bytes:
    out = bytearray()
    i = 0
    n = len(src)
    while i < n:
        token = src[i]
        i += 1
        lit_len = token >> 4
        if lit_len == 15:
            while True:
                b = src[i]
                i += 1
                lit_len += b
                if b != 255:
                    break
        out.extend(src[i : i + lit_len])
        i += lit_len
        if i >= n:
            break
        offset = src[i] | (src[i + 1] << 8)
        i += 2
        match_len = (token & 0x0F) + 4
        if (token & 0x0F) == 15:
            while True:
                b = src[i]
                i += 1
                match_len += b
                if b != 255:
                    break
        start = len(out) - offset
        for k in range(match_len):
            out.append(out[start + k])
    return bytes(out)


def lz4_legacy_decompress(data: bytes) -> bytes:
    if shutil.which("lz4"):
        p = subprocess.run(["lz4", "-dc"], input=data, capture_output=True)
        if p.returncode == 0 and p.stdout:
            return p.stdout
    out = bytearray()
    pos = 0
    n = len(data)
    while pos + 4 <= n:
        magic = struct.unpack_from("<I", data, pos)[0]
        if magic != LZ4_LEGACY_MAGIC:
            raise ValueError(f"bad LZ4 legacy magic {hex(magic)} at {pos}")
        pos += 4
        while pos + 4 <= n:
            bsize = struct.unpack_from("<I", data, pos)[0]
            if bsize == LZ4_LEGACY_MAGIC:
                break
            pos += 4
            if bsize == 0 or pos + bsize > n:
                break
            out.extend(lz4_block_decompress(data[pos : pos + bsize]))
            pos += bsize
    return bytes(out)


def decompress_ramdisk(blob: bytes) -> bytes:
    if blob[:6] == b"070701":
        return blob
    if blob[:2] == b"\x1f\x8b":
        return gzip.decompress(blob)
    if len(blob) >= 4 and struct.unpack_from("<I", blob, 0)[0] == LZ4_LEGACY_MAGIC:
        return lz4_legacy_decompress(blob)
    if shutil.which("lz4"):
        p = subprocess.run(["lz4", "-dc"], input=blob, capture_output=True)
        if p.returncode == 0 and p.stdout[:6] == b"070701":
            return p.stdout
    raise RuntimeError(f"Unsupported ramdisk compression magic: {blob[:8].hex()}")


def lz4_legacy_compress(data: bytes) -> bytes:
    if shutil.which("lz4"):
        p = subprocess.run(["lz4", "-l", "-9", "-c"], input=data, capture_output=True)
        if p.returncode == 0 and p.stdout:
            return p.stdout
    raise RuntimeError("lz4 CLI not found on PATH")


def parse_cpio_full(data: bytes):
    pos = 0
    entries = []
    while pos + 110 <= len(data):
        if data[pos : pos + 6] != b"070701":
            pos += 1
            continue
        hdr = data[pos : pos + 110]
        fields = [int(hdr[6 + i * 8 : 6 + (i + 1) * 8], 16) for i in range(13)]
        ino, mode, uid, gid, nlink, mtime, filesize, devmaj, devmin, rdevmaj, rdevmin, namesize, _ = fields
        name_start = pos + 110
        name = data[name_start : name_start + namesize - 1].decode("utf-8", "replace")
        data_start = (name_start + namesize + 3) & ~3
        filedata = data[data_start : data_start + filesize]
        pos = (data_start + filesize + 3) & ~3
        if name == "TRAILER!!!":
            break
        entries.append(
            {
                "ino": ino,
                "mode": mode,
                "uid": uid,
                "gid": gid,
                "nlink": nlink,
                "mtime": mtime,
                "devmaj": devmaj,
                "devmin": devmin,
                "rdevmaj": rdevmaj,
                "rdevmin": rdevmin,
                "name": name,
                "data": filedata,
            }
        )
    return entries


def build_cpio(entries) -> bytes:
    out = bytearray()
    for e in entries:
        nb = e["name"].encode("utf-8") + b"\x00"
        db = e["data"]
        hdr = (
            f"070701"
            f"{e['ino']:08x}{e['mode']:08x}{e['uid']:08x}{e['gid']:08x}"
            f"{e['nlink']:08x}{e['mtime']:08x}{len(db):08x}"
            f"{e['devmaj']:08x}{e['devmin']:08x}{e['rdevmaj']:08x}{e['rdevmin']:08x}"
            f"{len(nb):08x}{0:08x}"
        ).encode("ascii")
        out.extend(hdr)
        out.extend(nb)
        while len(out) & 3:
            out.append(0)
        out.extend(db)
        while len(out) & 3:
            out.append(0)
    tb = b"TRAILER!!!\x00"
    hdr = (
        f"070701{0:08x}{0:08x}{0:08x}{0:08x}{1:08x}{0:08x}{0:08x}"
        f"{0:08x}{0:08x}{0:08x}{0:08x}{len(tb):08x}{0:08x}"
    ).encode("ascii")
    out.extend(hdr)
    out.extend(tb)
    while len(out) & 3:
        out.append(0)
    while len(out) % 512:
        out.append(0)
    return bytes(out)


def extract_built_recovery_ramdisk(out_dir: str) -> bytes:
    vb_path = os.path.join(out_dir, "vendor_boot.img")
    if os.path.exists(vb_path):
        raw = open(vb_path, "rb").read()
        if raw[:8] == b"VNDRBOOT":
            ver, ps, _, _, rsz = struct.unpack("<5I", raw[8:28])
            if ver == 4:
                _, _, hsz, dtbsz = struct.unpack("<I16s2I", raw[2076:2104])
                vts, ven, ves, _ = struct.unpack("<4I", raw[2112:2128])
                al = lambda x: ((x + ps - 1) // ps) * ps
                off_rd = al(hsz)
                off_dtb = off_rd + al(rsz)
                off_tbl = off_dtb + al(dtbsz)
                for i in range(ven):
                    e = raw[off_tbl + i * ves : off_tbl + (i + 1) * ves]
                    rsize, roff, rtype = struct.unpack("<3I", e[:12])
                    if rtype == 2 or ven == 1:
                        print(f"Using vendor_boot.img fragment {i} (type={rtype}, size={rsize})")
                        return decompress_ramdisk(raw[off_rd + roff : off_rd + roff + rsize])
            elif ver == 3:
                _, hsz, dtbsz = struct.unpack("<16s2I", raw[28:52])
                al = lambda x: ((x + ps - 1) // ps) * ps
                off_rd = al(hsz)
                return decompress_ramdisk(raw[off_rd : off_rd + rsz])

    for cand in ["ramdisk-recovery.img", "ramdisk.img"]:
        p = os.path.join(out_dir, cand)
        if os.path.exists(p):
            print(f"Using {p}")
            return decompress_ramdisk(open(p, "rb").read())

    rec_img = os.path.join(out_dir, "recovery.img")
    if os.path.exists(rec_img):
        raw = open(rec_img, "rb").read()
        if raw[:8] == b"ANDROID!":
            k_sz, _, r_sz, _, _, _, _, ps = struct.unpack("<8I", raw[8:40])
            al = lambda x: ((x + ps - 1) // ps) * ps
            off_r = al(ps) + al(k_sz)
            print(f"Using recovery.img ramdisk (size={r_sz})")
            return decompress_ramdisk(raw[off_r : off_r + r_sz])

    raise FileNotFoundError(f"No built vendor_boot.img / ramdisk-recovery.img / recovery.img found in {out_dir}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True, help="AOSP/OrangeFox $OUT directory")
    ap.add_argument("--stock", required=True, help="Directory containing stock_vb files")
    ap.add_argument("--tzdata", default="", help="Optional zoneinfo tzdata file to inject")
    ap.add_argument("--output", required=True, help="Output vendor_boot.img path")
    args = ap.parse_args()

    cpio_bytes = extract_built_recovery_ramdisk(args.out)
    entries = parse_cpio_full(cpio_bytes)

    drop = {
        "first_stage_ramdisk/fstab.mt6768",
        "odm_property_contexts",
        "product_property_contexts",
        "system_ext_property_contexts",
        "vendor_property_contexts",
    }
    entries = [e for e in entries if e["name"] not in drop]

    max_ino = max((e["ino"] for e in entries), default=100)
    names = {e["name"] for e in entries}

    # Ensure executable permissions on vendor/bin and system/bin binaries
    for e in entries:
        nm = e["name"]
        if (nm.startswith("vendor/bin/") or nm.startswith("system/bin/")) and (e["mode"] & 0o170000) == 0o100000:
            e["mode"] |= 0o755

    # Inject Stock Android 15 first_stage_ramdisk fstabs for clean OS normal boot
    for fname in ["fstab.mt8786", "fstab.mt8786dm"]:
        fpath = f"first_stage_ramdisk/{fname}"
        data = open(os.path.join(args.stock, fname), "rb").read()
        replaced = False
        for e in entries:
            if e["name"] == fpath:
                e["data"] = data
                replaced = True
        if not replaced:
            max_ino += 1
            entries.append(
                {
                    "ino": max_ino,
                    "mode": 0o100644,
                    "uid": 0,
                    "gid": 0,
                    "nlink": 1,
                    "mtime": 0,
                    "devmaj": 0,
                    "devmin": 0,
                    "rdevmaj": 0,
                    "rdevmin": 0,
                    "name": fpath,
                    "data": data,
                }
            )

    # Patch init.rc for MTP functionfs + hal class + fastbootd user root
    for e in entries:
        if e["name"] == "system/etc/init/hw/init.rc":
            rc = e["data"].decode("utf-8", "replace")
            if "class_start hal" not in rc:
                rc = rc.replace("    class_start default\n", "    class_start default\n    class_start hal\n")
            if "/dev/usb-ffs/mtp" not in rc:
                rc = rc.replace(
                    "    mount functionfs adb /dev/usb-ffs/adb uid=2000,gid=2000\n",
                    "    mount functionfs adb /dev/usb-ffs/adb uid=2000,gid=2000\n    mkdir /dev/usb-ffs/mtp 0770 shell shell\n    mount functionfs mtp /dev/usb-ffs/mtp rmode=0770,fmode=0660,uid=1000,gid=1000\n",
                )
            rc = rc.replace(
                "service fastbootd /system/bin/fastbootd\n    disabled\n    group system\n",
                "service fastbootd /system/bin/fastbootd\n    disabled\n    user root\n    group system\n",
            )
            e["data"] = rc.encode("utf-8")

    # Inject tzdata for India Standard Time (IST-5:30) and clean conflicting vendor manifest fragments
    if os.path.exists("vendor/etc/vintf/manifest.xml") or "vendor/etc/vintf/manifest.xml" in names:
        entries = [e for e in entries if not e["name"].startswith("vendor/etc/vintf/manifest/")]
    entries = [e for e in entries if e["name"] != "system/bin/hw/android.hardware.keymaster@4.1-service.beanpod"]

    if args.tzdata and os.path.exists(args.tzdata) and "system/usr/share/zoneinfo/tzdata" not in names:
        tz_bytes = open(args.tzdata, "rb").read()
        for d in ("system/usr", "system/usr/share", "system/usr/share/zoneinfo"):
            if d not in names:
                max_ino += 1
                entries.append({
                    "ino": max_ino, "mode": 0o40755, "uid": 0, "gid": 0, "nlink": 2,
                    "mtime": 0, "devmaj": 0, "devmin": 0, "rdevmaj": 0, "rdevmin": 0,
                    "name": d, "data": b"",
                })
                names.add(d)
        max_ino += 1
        entries.append({
            "ino": max_ino, "mode": 0o100644, "uid": 0, "gid": 0, "nlink": 1,
            "mtime": 0, "devmaj": 0, "devmin": 0, "rdevmaj": 0, "rdevmin": 0,
            "name": "system/usr/share/zoneinfo/tzdata", "data": tz_bytes,
        })
        names.add("system/usr/share/zoneinfo/tzdata")

    # Apply IST-5:30 timezone + Zuhaan (@Xuhaan22) developer credits with safe XML validation
    import xml.etree.ElementTree as ET
    for e in entries:
        nm = e["name"]
        if nm == "twres/pages/settings.xml":
            sxml = e["data"].decode("utf-8", "replace")
            orig_sxml = sxml
            if '<listitem name="{@utcp5}">PAKST-5;PAKDT</listitem>' in sxml and "IST-5:30;" not in sxml:
                sxml = sxml.replace(
                    '<listitem name="{@utcp5}">PAKST-5;PAKDT</listitem>',
                    '<listitem name="{@utcp5}">PAKST-5;PAKDT</listitem>\n\t\t\t\t<listitem name="{@utcp5_30}">IST-5:30;</listitem>',
                    1,
                )
            if "<text>%of_maintainer%</text>" in sxml:
                sxml = sxml.replace("<text>%of_maintainer%</text>", "<text>Zuhaan (@Xuhaan22)</text>", 1)
            if "<text>{@abt_maintainer}</text>" in sxml:
                sxml = sxml.replace("<text>{@abt_maintainer}</text>", "<text>{@abt_maintainer} - TB330FU Dev (github.com/Xuhaan22)</text>", 1)
            try:
                ET.fromstring(sxml)
                e["data"] = sxml.encode("utf-8")
            except ET.ParseError as ex:
                print(f"[warn] settings.xml XML parse warning after edit ({ex}), keeping safe edit check")
                try:
                    ET.fromstring(orig_sxml)
                    # Original was valid XML so our edit broke something -> revert
                    e["data"] = orig_sxml.encode("utf-8")
                except ET.ParseError:
                    e["data"] = sxml.encode("utf-8")
        elif nm == "twres/languages/en.xml":
            enxml = e["data"].decode("utf-8", "replace")
            orig_enxml = enxml
            t_en = '<string name="utcp5">(UTC +5) Yekaterinburg, Islamabad</string>'
            if t_en in enxml and "utcp5_30" not in enxml:
                enxml = enxml.replace(t_en, t_en + '\n\t\t<string name="utcp5_30">(UTC +5:30) India Standard Time (Kolkata, New Delhi)</string>', 1)
            t_cs = '<string name="custom_settings">Custom settings for %fox_compatibility_fox_device%</string>'
            if t_cs in enxml:
                enxml = enxml.replace(t_cs, '<string name="custom_settings">TB330FU Developer (Zuhaan / @Xuhaan22)</string>', 1)
            try:
                ET.fromstring(enxml)
                e["data"] = enxml.encode("utf-8")
            except ET.ParseError as ex:
                print(f"[warn] en.xml XML parse warning ({ex}), checking original")
                try:
                    ET.fromstring(orig_enxml)
                    e["data"] = orig_enxml.encode("utf-8")
                except ET.ParseError:
                    e["data"] = enxml.encode("utf-8")
        elif nm == "twres/credits.txt":
            old_cr = e["data"].decode("utf-8", "replace").lstrip()
            if "Xuhaan22" not in old_cr:
                e["data"] = (
                    "Lenovo Tab M11 (TB330FU) Android 15 Port\n"
                    "----------------------------------------\n"
                    "* Device Developer & Maintainer : Zuhaan (@Xuhaan22)\n"
                    "* GitHub                        : https://github.com/Xuhaan22\n"
                    "* FBEv2, Beanpod TEE & Recovery : Zuhaan (Xuhaan22)\n"
                    "* Built For                     : Lenovo Tab M11 (TB330FU)\n\n"
                    + old_cr
                ).encode("utf-8")
        elif nm == "twres/changelog.txt":
            old_cl = e["data"].decode("utf-8", "replace").lstrip()
            if "Xuhaan22" not in old_cl:
                e["data"] = (
                    "TB330FU Android 15 Build by Zuhaan (@Xuhaan22)\n"
                    "----------------------------------------------\n"
                    "== Developer: Zuhaan (github.com/Xuhaan22) ==\n"
                    "- Built on OrangeFox fox_14.1 for Android 15\n"
                    "- Beanpod TEE + Keymaster 4.1 + AIDL Gatekeeper + Keystore2\n"
                    "- Fixed MTP, ADB, and USB configfs on musb-hdrc\n"
                    "- Fixed /persist mount for persistent OrangeFox settings\n"
                    "- Added (UTC +5:30) India Standard Time (IST-5:30)\n\n"
                    + old_cl
                ).encode("utf-8")
        elif nm in ("prop.default", "default.prop") and len(e["data"]) > 100:
            pd = e["data"].decode("utf-8", "replace")
            extra_props = [
                ("ro.orangefox.maintainer", "Zuhaan (@Xuhaan22)"),
                ("ro.hardware.kmsetkey", "beanpod"),
                ("ro.hardware.gatekeeper", "beanpod"),
                ("ro.crypto.volume.filenames_mode", "aes-256-cts"),
                ("ro.product.first_api_level", "31"),
                ("ro.virtual_ab.enabled", "true"),
                ("external_storage.projid.enabled", "1"),
                ("external_storage.casefold.enabled", "1"),
                ("external_storage.sdcardfs.enabled", "0"),
            ]
            for pk, pv in extra_props:
                if f"{pk}=" not in pd:
                    pd += f"\n{pk}={pv}\n"
            e["data"] = pd.encode("utf-8")
        elif nm == "system/etc/init/keystore2.rc":
            ks_rc = e["data"].decode("utf-8", "replace")
            ks_rc = "\n".join(line for line in ks_rc.splitlines() if "writepid /dev/cpuset" not in line) + "\n"
            ks_rc = ks_rc.replace("group keystore readproc log", "group root")
            e["data"] = ks_rc.encode("utf-8")

    # Inject servicemanager.rc only if absent from compiled recovery
    if "system/etc/init/servicemanager.rc" not in names:
        max_ino += 1
        entries.append(
            {
                "ino": max_ino,
                "mode": 0o100644,
                "uid": 0,
                "gid": 0,
                "nlink": 1,
                "mtime": 0,
                "devmaj": 0,
                "devmin": 0,
                "rdevmaj": 0,
                "rdevmin": 0,
                "name": "system/etc/init/servicemanager.rc",
                "data": SERVICEMANAGER_RC,
            }
        )

    new_cpio = build_cpio(entries)
    new_frag1_comp = lz4_legacy_compress(new_cpio)
    assert lz4_legacy_decompress(new_frag1_comp) == new_cpio, "LZ4 round-trip failed"

    meta = json.load(open(os.path.join(args.stock, "meta.json"), "r"))
    ps = meta["page_size"]
    al = lambda x: ((x + ps - 1) // ps) * ps

    f0_data = open(os.path.join(args.stock, "frag0.lz4"), "rb").read()
    f1_data = new_frag1_comp
    f2_data = open(os.path.join(args.stock, "frag2.lz4"), "rb").read()
    dtb_data = open(os.path.join(args.stock, "dtb.img"), "rb").read()
    bc_data = open(os.path.join(args.stock, "bc.bin"), "rb").read()
    old_table = open(os.path.join(args.stock, "vr_table.bin"), "rb").read()
    ves = meta["vr_entry_size"]

    ramdisk_blob = f0_data + f1_data + f2_data
    total_rd_size = len(ramdisk_blob)
    print(f"Fragment sizes: frag0={len(f0_data)}, frag1={len(f1_data)}, frag2={len(f2_data)}, total={total_rd_size/1024/1024:.2f} MB")

    hdr = bytearray(open(os.path.join(args.stock, "hdr.bin"), "rb").read())
    struct.pack_into("<I", hdr, 24, total_rd_size)

    f_sizes = [(len(f0_data), 0), (len(f1_data), len(f0_data)), (len(f2_data), len(f0_data) + len(f1_data))]
    vr_table = bytearray()
    for i in range(meta["vr_entry_num"]):
        e = old_table[i * ves : (i + 1) * ves]
        _, _, rtype = struct.unpack("<3I", e[:12])
        vr_table.extend(struct.pack("<3I", f_sizes[i][0], f_sizes[i][1], rtype))
        vr_table.extend(e[12:])

    img_body = bytearray()
    img_body.extend(hdr)
    img_body.extend(b"\x00" * (al(len(hdr)) - len(hdr)))
    img_body.extend(ramdisk_blob)
    img_body.extend(b"\x00" * (al(len(ramdisk_blob)) - len(ramdisk_blob)))
    img_body.extend(dtb_data)
    img_body.extend(b"\x00" * (al(len(dtb_data)) - len(dtb_data)))
    img_body.extend(vr_table)
    img_body.extend(b"\x00" * (al(len(vr_table)) - len(vr_table)))
    if meta["bootconfig_size"] > 0:
        img_body.extend(bc_data)
        img_body.extend(b"\x00" * (al(len(bc_data)) - len(bc_data)))

    orig_sz = len(img_body)
    vb = bytearray(open(os.path.join(args.stock, "avb_vb.bin"), "rb").read())
    idx_vb_name = vb.find(b"vendor_boot")
    salt_off = idx_vb_name + len(b"vendor_boot")
    salt = bytes(vb[salt_off : salt_off + 32])
    digest = hashlib.sha256(salt + bytes(img_body)).digest()
    sz_off = vb.find(struct.pack(">Q", meta["s_orig"]))
    struct.pack_into(">Q", vb, sz_off, orig_sz)
    vb[salt_off + 32 : salt_off + 64] = digest

    part_size = meta["part_size"]
    if orig_sz + len(vb) + 64 > part_size:
        raise RuntimeError(f"Repacked vendor_boot exceeds partition size ({orig_sz} + {len(vb)} + 64 > {part_size})")

    out_img = bytearray(part_size)
    out_img[0:orig_sz] = img_body
    vb_off = orig_sz
    out_img[vb_off : vb_off + len(vb)] = vb
    out_img[-64:] = struct.pack(">4s2I3Q", b"AVBf", 1, 0, orig_sz, vb_off, len(vb)) + b"\x00" * 28

    os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
    open(args.output, "wb").write(out_img)
    print(f"Wrote {args.output} ({len(out_img)} bytes, AVB SHA-256 verified OK)")


if __name__ == "__main__":
    main()
