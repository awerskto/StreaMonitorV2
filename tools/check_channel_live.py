#!/usr/bin/env python3
"""Sprawdza, czy kanał nadaje: przez proxy i bezpośrednio.

Używa tego samego endpointu co aplikacja (`get_edge_hls_url_ajax`), bo
`room-status` nie istnieje już.
"""
import json
import sys
import time

import requests

UA = ("Mozilla/5.0 (X11; Ubuntu; x86_64; rv:135.0) Gecko/20100101 Firefox/135.0")
URL = "https://chaturbate.com/get_edge_hls_url_ajax/"


def check(room, proxy=None):
    session = requests.Session()
    session.headers.update({"User-Agent": UA, "X-Requested-With": "XMLHttpRequest"})
    if proxy:
        session.proxies = {"http": proxy, "https": proxy}
    try:
        r = session.post(URL, data={"room_slug": room, "bandwidth": "high"}, timeout=25)
        data = r.json()
        status = data.get("room_status")
        url = bool(data.get("url"))
        return status, url, None
    except Exception as e:
        return None, None, str(e)[:70]


def main():
    channels = sys.argv[1:] or ["aoifeoneal", "_happymeal"]
    proxies = json.load(open("proxies.json"))
    pool = proxies.get("_pool", [])
    for room in channels:
        print(f"=== {room} ===")
        status, has_url, err = check(room)
        print(f"  bez proxy:   status={status} url={has_url} err={err}")
        for p in pool:
            status, has_url, err = check(room, p)
            print(f"  {p:34s} status={status} url={has_url} err={err}")
            time.sleep(1)


if __name__ == "__main__":
    main()
