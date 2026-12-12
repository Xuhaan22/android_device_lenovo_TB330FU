#
# Copyright (C) 2024 The Android Open Source Project
# Copyright (C) 2024 SebaUbuntu's TWRP device tree generator
#
# SPDX-License-Identifier: Apache-2.0
#

# Inherit from those products. Most specific first.
$(call inherit-product, $(SRC_TARGET_DIR)/product/core_64_bit.mk)
$(call inherit-product, $(SRC_TARGET_DIR)/product/full_base_telephony.mk)

# Inherit some common TWRP/OrangeFox stuff.
$(call inherit-product, vendor/twrp/config/common.mk)

# Inherit from TB330FU device
$(call inherit-product, device/lenovo/TB330FU/device.mk)

PRODUCT_DEVICE := TB330FU
PRODUCT_NAME := twrp_TB330FU
PRODUCT_BRAND := Lenovo
PRODUCT_MODEL := TB330FU
PRODUCT_MANUFACTURER := lenovo

PRODUCT_GMS_CLIENTID_BASE := android-lenovo

PRODUCT_BUILD_PROP_OVERRIDES += \
    PRIVATE_BUILD_DESC="vnd_barley_row_wifi-user 15 AP3A.240905.015.A2 S2003138_261010_ROW release-keys"

BUILD_FINGERPRINT := Lenovo/TB330FU/TB330FU:15/AP3A.240905.015.A2/S2003138_261010_ROW:user/release-keys
