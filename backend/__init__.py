"""お客さまの素材の切り替え（customer_mode）は、どの命令から始めても効くように、ここで見る。"""
import os as _os

if _os.environ.get("AVS_CUSTOMER_MATERIAL"):
    from backend import customer_mode as _customer_mode

    if _customer_mode.on():
        _customer_mode.enter()
