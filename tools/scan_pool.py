#!/usr/bin/env python3
"""Skanuje kanały z puli proxy: które z nich nadają teraz.

Przechodzi po każdym kanale z `proxies.json` i pyta o status przez jego
serwer (lub przez całą pulę, gdy kanał nie ma własnej listy).
"""
import json
import sys
import time

import requests

UA = ("Mozilla/5.0 (X11; Ubuntu; x86_64; rv:135.0) Gecko/20100101 Firefox/135.0")
URL = "https://chaturbate.com/get_edge_hls_url_ajax/"


def status_of(room, proxy=None):
    session = requests.Session()
    session.headers.update({"User-Agent": UA, "X-Requested-With": "XMLHttpRequest"})
    if proxy:
        session.proxies = {"http": proxy, "https": proxy}
    try:
        r = session.post(URL, data={"room_slug": room, "bandwidth": "high"}, timeout=20)
        data = r.json()
        return data.get("room_status"), bool(data.get("url"))
    except Exception:
        return None, False


def main():
    proxies = json.load(open("proxies.json"))
    pool = proxies.get("_pool", [])
    rooms = set()
    for key in proxies:
        if key.startswith("_") or "/" not in key:
            continue
        rooms.add(key.split("/", 1)[1])
    print(f"kanałów do sprawdzenia: {len(rooms)}\n")

    live = []
    for room in sorted(rooms):
        own = proxies.get(f"Chaturbate/{room}") or []
        servers = own or pool[:3]
        for p in servers:
            status, has_url = status_of(room, p)
            if status == "public" and has_url:
                live.append((room, p))
                print(f"  NADAJE  {room:24s} przez {p}")
                break
            time.sleep(0.6)
        else:
            print(f"  offline {room}")

    print(f"\nnadających: {len(live)}")
    if live:
        print("JSON do skopiowania:")
        print(json.dumps({f"Chaturbate/{r}": [p] for r, p in live}, indent=2))


if __name__ == "__main__":
    main()
