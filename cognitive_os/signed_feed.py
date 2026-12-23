"""Owner-opt-in pull of the fixed public signed Ship release channel.

This module never accepts a URL from the network or remote API. The local
ReleaseStore remains the only authority on cryptographic trust and selection.
"""
import json
import re
import time
import sqlite3
from zipfile import BadZipFile
from http.client import HTTPException
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler

REQUEST_URL = "https://raw.githubusercontent.com/chenzihuan67/cognitive-os/release/cognitive-os-signer/request.json"
ASSET_ROOT = "https://github.com/chenzihuan67/cognitive-os/releases/download/"
HOSTS = {"github.com", "raw.githubusercontent.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"}
MAX_ARCHIVE = 8 << 20
SHA = re.compile(r"[a-f0-9]{40}\Z")

def allowed(url):
    p=urlsplit(url)
    return p.scheme=="https" and p.hostname in HOSTS and p.port in (None,443) and p.username is None and p.password is None

class FixedRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not allowed(newurl):
            raise ValueError("Unexpected release redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)

def fetch(url, limit):
    if not allowed(url):
        raise ValueError("Unexpected release origin")
    with build_opener(FixedRedirect()).open(Request(url, headers={"User-Agent":"Cognitive-OS-Ship","Cache-Control":"no-cache"}),timeout=8) as response:
        if not allowed(response.geturl()):
            raise ValueError("Unexpected release origin")
        data=response.read(limit+1)
    if len(data)>limit:
        raise ValueError("Release response exceeds limit")
    return data

class SignedFeed:
    def __init__(self, getter=fetch, clock=time.monotonic, interval=60):
        self.getter=getter; self.clock=clock; self.interval=interval; self.next_check=0

    def poll(self, store):
        state=store.status()
        if not state["automatic"] or not state["trusted"] or state["pending"] or state["trial"]:
            return False
        now=self.clock()
        if now<self.next_check:
            return False
        self.next_check=now+self.interval
        try:
            request=json.loads(self.getter(REQUEST_URL,4096))
            if set(request)!={"schema","commit"} or request["schema"]!="cognitive-os-ship-request:1":
                raise ValueError("Invalid request")
            commit=request["commit"]
            if commit is None:
                return False
            if not isinstance(commit,str) or not SHA.fullmatch(commit):
                raise ValueError("Invalid release commit")
            if commit in (state["active"], state["previous"]):
                return False
            # Never restage a historical/rejected/superseded release.
            from contextlib import closing
            with closing(store.db()) as db:
                if db.execute("SELECT 1 FROM releases WHERE commit_id=?",(commit,)).fetchone():
                    return False
            base=ASSET_ROOT+"ship-signed-"+commit+"/"
            manifest=json.loads(self.getter(base+"release.json",16384))
            if not isinstance(manifest,dict) or manifest.get("commit")!=commit:
                raise ValueError("Release commit mismatch")
            size=manifest.get("size")
            if type(size) is not int or not 0<size<=MAX_ARCHIVE:
                raise ValueError("Invalid release size")
            signature=self.getter(base+"release.sig",64)
            if len(signature)!=64:
                raise ValueError("Invalid signature size")
            archive=self.getter(base+"release.zip",size)
            # Check current owner authorization again before staging.
            current=store.status()
            if not current["automatic"] or not current["trusted"] or current["pending"] or current["trial"]:
                return False
            store.stage(manifest,signature,archive,only_if_idle=True)
            print("Signed publication verified and staged.",flush=True)
            return True
        except (OSError,ValueError,TypeError,KeyError,RuntimeError,sqlite3.Error,BadZipFile,HTTPException,EOFError):
            # The current application keeps running; subsequent poll is bounded.
            # Do not print external response content or retry mutating operations.
            print("Signed publication not ready or not verified; existing version preserved.",flush=True)
            return False
