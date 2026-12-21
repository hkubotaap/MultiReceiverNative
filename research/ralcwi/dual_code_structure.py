# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Exact small-support relations of a frozen empirical binary affine model.

This changes the representation of the model, not its constraints or any data.
Small circuits may expose channel-code structure; they do not prove a vendor
polynomial, distinguish systematic bits, or decode speech on their own.
"""
from collections import defaultdict
import itertools
import math

import numpy as np


def affine_kernel(matrix,expected):
    raw=np.asarray(matrix);parity=np.asarray(expected)
    if raw.ndim != 2 or parity.shape != (len(raw),) or not np.isin(raw,[0,1]).all() or not np.isin(parity,[0,1]).all():
        raise ValueError("Expected a binary matrix and matching affine parity")
    h=raw.astype(np.uint8,copy=True);rhs=parity.astype(np.uint8,copy=True)
    pivots=[];row=0
    for col in range(h.shape[1]):
        indices=np.flatnonzero(h[row:,col])
        if not len(indices):continue
        other=row+int(indices[0]);h[[row,other]]=h[[other,row]];rhs[[row,other]]=rhs[[other,row]]
        mask=h[:,col].astype(bool);mask[row]=False
        h[mask]^=h[row];rhs[mask]^=rhs[row]
        pivots.append(col);row+=1
        if row == len(h):break
    if rhs[row:].any():raise ValueError("Inconsistent affine constraints")
    free=[i for i in range(h.shape[1]) if i not in set(pivots)]
    generator=np.zeros((len(free),h.shape[1]),np.uint8)
    generator[:,free]=np.eye(len(free),dtype=np.uint8)
    generator[:,pivots]=h[:row,free].T
    origin=np.zeros(h.shape[1],np.uint8);origin[pivots]=rhs[:row]
    return generator,origin


def small_circuits(generator,maximum_weight=6):
    """All inclusion-minimal zero-XOR column sets up to weight6.

    Every subset of size<=3 is indexed by its full <=128bit signature. Every
    pair in each collision bucket is considered, including the zero bucket.
    Taking symmetric differences also handles overlapping subsets correctly.
    """
    g=np.asarray(generator)
    if g.ndim != 2 or g.shape[0] > 128 or not np.isin(g,[0,1]).all() or not 1 <= maximum_weight <= 6:
        raise ValueError("Expected a binary generator with at most128 rows and weight1..6")
    signatures=[int.from_bytes(np.packbits(col.astype(np.uint8)).tobytes(),"big") for col in g.T]
    dynamic=[i for i,value in enumerate(signatures) if value]
    if len(dynamic) > 225 or g.shape[1] > 511:raise ValueError("Exact search exceeds the bounded research size")
    found={1 << i for i,value in enumerate(signatures) if not value}
    maximum_subset=min(3,maximum_weight)
    count=sum(math.comb(len(dynamic),size) for size in range(1,maximum_subset+1))
    if not count:
        return {"circuits":[[i] for i,value in enumerate(signatures) if not value],
            "subset_rows_examined":0,"collision_buckets":0,"collision_pairs_examined":0,
            "distinct_zero_xor_sets_before_minimal_filter":len(found),"maximum_weight":maximum_weight,"exact_within_weight_bound":True}
    table=np.empty(count,dtype=[("high","<u8"),("low","<u8"),("code","<u4"),("size","u1")])
    at=0
    # Fill triples in batches without constructing a million Python tuples.
    for size in range(1,min(2,maximum_subset)+1):
        for part in itertools.combinations(dynamic,size):
            signature=0;code=0
            for j,position in enumerate(part):signature^=signatures[position];code|=position << (9*j)
            table[at]=(signature >> 64,signature & ((1<<64)-1),code,size);at+=1
    if maximum_subset == 3:
        low=np.asarray([value&((1<<64)-1) for value in signatures],np.uint64)
        high=np.asarray([value>>64 for value in signatures],np.uint64)
        for index,a in enumerate(dynamic[:-2]):
            rest=np.asarray(dynamic[index+1:],np.uint32);ii,jj=np.triu_indices(len(rest),1)
            b,c=rest[ii],rest[jj];end=at+len(b)
            table["high"][at:end]=high[a]^high[b]^high[c]
            table["low"][at:end]=low[a]^low[b]^low[c]
            table["code"][at:end]=np.uint32(a)|(b<<9)|(c<<18)
            table["size"][at:end]=3;at=end
    if at != count:raise AssertionError("Subset count mismatch")
    table.sort(order=["high","low","size","code"])
    same=(table["high"][1:] == table["high"][:-1])&(table["low"][1:] == table["low"][:-1])
    starts=np.r_[0,np.flatnonzero(~same)+1];ends=np.r_[starts[1:],len(table)]
    collision_buckets=0;pair_comparisons=0
    def decode(record):
        code=int(record["code"])
        return sum(1 << ((code>>(9*j))&511) for j in range(int(record["size"])))
    for start,end in zip(starts,ends):
        zero=not table["high"][start] and not table["low"][start]
        if end-start < 2 and not zero:continue
        masks=[decode(row) for row in table[start:end]]
        if zero:found.update(masks)
        if len(masks) > 1:
            collision_buckets+=1;pair_comparisons+=len(masks)*(len(masks)-1)//2
            for left,right in itertools.combinations(masks,2):
                value=left^right
                if value and value.bit_count() <= maximum_weight:found.add(value)
    minimal=[]
    for value in sorted(found,key=lambda x:(x.bit_count(),x)):
        if value.bit_count() <= maximum_weight and not any(value&other == other for other in minimal):minimal.append(value)
    return {"circuits":[[i for i in range(g.shape[1]) if value&(1<<i)] for value in minimal],
        "subset_rows_examined":count,"collision_buckets":collision_buckets,"collision_pairs_examined":pair_comparisons,
        "distinct_zero_xor_sets_before_minimal_filter":len(found),"maximum_weight":maximum_weight,"exact_within_weight_bound":True}
