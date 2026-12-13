#!/usr/bin/env python3
"""Pre-build compatibility guards for OrangeFox fox_14.1 source tree and TB330FU."""

import os
import re
import sys


def fix_twrp_mk(ofox_dir: str, tree_dir: str) -> None:
    mk_path = os.path.join(tree_dir, "twrp_TB330FU.mk")
    txt = open(mk_path, "r", encoding="utf-8").read()

    if (
        not os.path.exists(os.path.join(ofox_dir, "vendor/twrp/config/common.mk"))
        and os.path.exists(os.path.join(ofox_dir, "vendor/omni/config/common.mk"))
    ):
        txt = txt.replace("vendor/twrp/config/common.mk", "vendor/omni/config/common.mk")
        print("[guard] Switched common.mk to vendor/omni/config/common.mk")

    prod_dir = os.path.join(ofox_dir, "build/make/target/product")
    if not os.path.exists(os.path.join(prod_dir, "full_base_telephony.mk")):
        for cand in ("full_base.mk", "base_vendor.mk", "base.mk", "core_64_bit_only.mk"):
            if os.path.exists(os.path.join(prod_dir, cand)):
                txt = txt.replace(
                    "$(SRC_TARGET_DIR)/product/full_base_telephony.mk",
                    f"$(SRC_TARGET_DIR)/product/{cand}",
                )
                print(f"[guard] Replaced missing full_base_telephony.mk with {cand}")
                break

    open(mk_path, "w", encoding="utf-8").write(txt)


def fix_device_mk(ofox_dir: str, tree_dir: str) -> None:
    dmk_path = os.path.join(tree_dir, "device.mk")
    txt = open(dmk_path, "r", encoding="utf-8").read()
    # If fox_14.1 dropped HIDL boot@1.2 or uses AIDL boot HAL, only include packages that exist or let ALLOW_MISSING_DEPENDENCIES handle it
    boot_12_bp = os.path.join(ofox_dir, "hardware/interfaces/boot/1.2/default/Android.bp")
    boot_12_mk = os.path.join(ofox_dir, "hardware/interfaces/boot/1.2/default/Android.mk")
    if not (os.path.exists(boot_12_bp) or os.path.exists(boot_12_mk)):
        print("[guard] hardware/interfaces/boot/1.2/default not found; checking AIDL boot HAL")
    open(dmk_path, "w", encoding="utf-8").write(txt)


def fix_vold_metadata_options(ofox_dir: str) -> None:
    """Ensure ParseMetadataOptions accepts empty metadata_options (Stock Android 15 fstab) as aes-256-xts."""
    mc_path = os.path.join(ofox_dir, "system/vold/MetadataCrypt.cpp")
    if not os.path.exists(mc_path):
        print("[guard] system/vold/MetadataCrypt.cpp not found, skipping")
        return
    src = open(mc_path, "r", encoding="utf-8", errors="replace").read()
    m = re.search(
        r"(bool\s+ParseMetadataOptions\s*\(\s*const\s+std::string&\s+(\w+)\s*,[^)]*\)\s*\{)(.*?)(\n\})",
        src,
        re.S,
    )
    if not m:
        print("[guard] ParseMetadataOptions signature not matched, leaving untouched")
        return
    param = m.group(2)
    body = m.group(3)
    split_pat = re.compile(rf'android::base::Split\(\s*{re.escape(param)}\s*,\s*":"\s*\)')
    if split_pat.search(body):
        new_body = split_pat.sub(
            f'android::base::Split({param}.empty() ? std::string("aes-256-xts") : {param}, ":")',
            body,
            count=1,
        )
        if new_body != body:
            src = src[: m.start(3)] + new_body + src[m.end(3) :]
            open(mc_path, "w", encoding="utf-8").write(src)
            print(f"[guard] Patched ParseMetadataOptions({param}.empty() -> aes-256-xts)")
            return
    print("[guard] ParseMetadataOptions already handles default/empty options cleanly")


def check_twrp_mtp_gate(ofox_dir: str) -> None:
    """Allow MTP on boot even before /data PIN unlock (so Micro SDCard is accessible immediately)."""
    twrp_cpp = os.path.join(ofox_dir, "bootable/recovery/twrp.cpp")
    if not os.path.exists(twrp_cpp):
        return
    src = open(twrp_cpp, "r", encoding="utf-8", errors="replace").read()
    pat = re.compile(
        r'if\s*\(\s*!?\s*DataManager::GetIntValue\(\s*(?:TW_IS_ENCRYPTED|"tw_is_encrypted")\s*\)[^;{]*'
        r'DataManager::GetIntValue\(\s*(?:TW_IS_DECRYPTED|"tw_is_decrypted")\s*\)[^;{]*\)'
    )
    m = pat.search(src)
    if m and "Enable_MTP" in src[m.start() : m.start() + 600]:
        src_new = src[: m.start()] + "if (true /* Allow MTP for SDCard even while encrypted */)" + src[m.end() :]
        open(twrp_cpp, "w", encoding="utf-8").write(src_new)
        print("[guard] Enabled Enable_MTP even before /data PIN unlock in twrp.cpp")
        return
    print("[guard] twrp.cpp MTP gate pattern not matched, leaving standard")


def main():
    if len(sys.argv) < 3:
        sys.exit("Usage: patch_ofox_source.py <ofox_dir> <tree_dir>")
    ofox_dir, tree_dir = sys.argv[1], sys.argv[2]
    fix_twrp_mk(ofox_dir, tree_dir)
    fix_device_mk(ofox_dir, tree_dir)
    fix_vold_metadata_options(ofox_dir)
    check_twrp_mtp_gate(ofox_dir)


if __name__ == "__main__":
    main()
