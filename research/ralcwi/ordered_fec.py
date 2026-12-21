# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Reliability-ordered affine-code candidate search on the frozen empirical matrix.

This is an offline research candidate decoder, not verified RALCWI FEC or speech
decoding. A unique best searched candidate is not proof of the transmitted word.
Uncovered bits are never changed. No receiver or recording-library writes.
"""
import argparse
from collections import Counter
import itertools
import json
from pathlib import Path

import numpy as np

from linear_constraints import syndrome
from ralcwi_lab import sha256


def reliability_basis(matrix,syndrome_bits,reliability):
    """Eliminate least reliable columns first; transform the syndrome alongside H."""
    h=np.asarray(matrix,np.uint8).copy()
    s=np.asarray(syndrome_bits,np.uint8).copy()
    pivots=[]
    row=0
    for col in np.argsort(reliability,kind="stable"):
        candidates=np.flatnonzero(h[row:,col])
        if not len(candidates):continue
        other=row+int(candidates[0])
        h[[row,other]]=h[[other,row]]
        s[[row,other]]=s[[other,row]]
        mask=h[:,col].astype(bool)
        mask[row]=False
        h[mask]^=h[row]
        s[mask]^=s[row]
        pivots.append(int(col));row+=1
        if row == len(h):break
    if row != len(h):raise ValueError("Empirical parity rows must be independent")
    free=np.asarray([i for i in range(h.shape[1]) if i not in set(pivots)],int)
    return np.asarray(pivots,int),free,h[:,free],s


class OrderedCandidateDecoder:
    def __init__(self,matrix,expected):
        matrix=np.asarray(matrix)
        expected=np.asarray(expected)
        if (matrix.ndim != 2 or matrix.shape[1] != 288 or not len(matrix)
                or expected.shape != (len(matrix),) or not np.isin(matrix,[0,1]).all() or not np.isin(expected,[0,1]).all()):
            raise ValueError("Expected a binary matrix with288 columns and matching affine parity")
        self.matrix=matrix.astype(np.uint8,copy=True)
        self.expected=expected.astype(np.uint8,copy=True)
        self.covered=np.flatnonzero(self.matrix.any(axis=0))
        self.compact=self.matrix[:,self.covered]
        reliability_basis(self.compact,np.zeros(len(self.matrix),np.uint8),np.arange(len(self.covered)))

    def decode(self,payloads,soft_values,information_bits=16,order=2,minimum_gap=.05,maximum_flips=20):
        data=np.asarray(payloads)
        if data.dtype != np.uint8 or data.ndim != 2 or data.shape[1] != 36:raise ValueError("Expected N x36 uint8 packets")
        bits=np.unpackbits(data,axis=1)
        soft=np.asarray(soft_values,float)
        if (soft.shape != bits.shape or not np.isfinite(soft).all() or np.any((soft < 0) != bits)
                or not np.allclose(soft[:,1::2],2-np.abs(soft[:,0::2]),atol=1e-5)):
            raise ValueError("Expected matching-sign paired4FSK soft values")
        if not (1 <= information_bits <= 96 and 0 <= order <= 2 and minimum_gap >= 0 and np.isfinite(minimum_gap) and 0 <= maximum_flips <= 288):
            raise ValueError("Invalid candidate search bounds")
        output=bits.copy()
        statuses=np.zeros(len(data),np.uint8)
        reports=[]
        syn=syndrome(data,self.matrix,self.expected)
        for packet in range(len(data)):
            if not syn[packet].any():
                reports.append({"packet":packet,"status":"syndrome_zero","changed_bits":0})
                continue
            confidence=np.abs(soft[packet]).copy()
            y=confidence[0::2]
            confidence[0::2]=np.where(y <= 2,y,2*y-2)
            pivots,free,relation,rhs=reliability_basis(self.compact,syn[packet],confidence[self.covered])
            selected=free[np.argsort(confidence[self.covered[free]],kind="stable")[:information_bits]]
            # The free-coordinate assignments are all distinct, so no duplicate words.
            subsets=[part for weight in range(min(order,len(selected))+1) for part in itertools.combinations(map(int,selected),weight)]
            free_errors=np.zeros((len(subsets),len(free)),np.uint8)
            free_index={int(position):i for i,position in enumerate(free)}
            for i,part in enumerate(subsets):
                for position in part:free_errors[i,free_index[position]]=1
            pivot_errors=((free_errors @ relation.T)&1)^rhs
            errors=np.zeros((len(subsets),288),np.uint8)
            errors[:,self.covered[pivots]]=pivot_errors
            errors[:,self.covered[free]]=free_errors
            candidates=bits[packet]^errors
            pairs=candidates.reshape(len(candidates),144,2).astype(float)
            levels=(1-2*pairs[:,:,0])*(1+2*pairs[:,:,1])
            costs=np.sum((soft[packet,0::2][None,:]-levels)**2,axis=1)
            ranked=np.argsort(costs,kind="stable")
            winner=int(ranked[0])
            gap=float(costs[ranked[1]]-costs[winner]) if len(ranked)>1 else None
            flips=int(errors[winner].sum())
            report={"packet":packet,"searched_candidates":len(candidates),"best_symbol_squared_distance":float(costs[winner]),
                    "metric_gap":gap,"proposed_flips":flips}
            if gap is not None and gap <= minimum_gap:
                statuses[packet]=2;report["status"]="ambiguous_metric"
            elif flips > maximum_flips:
                statuses[packet]=3;report["status"]="flip_limit_rejected"
            else:
                output[packet]=candidates[winner]
                statuses[packet]=1;report["status"]="candidate_under_empirical_model"
                report["flipped_positions"]=np.flatnonzero(errors[winner]).tolist()
            reports.append(report)
        packed=np.packbits(output,axis=1)
        accepted=statuses <= 1
        if syndrome(packed[accepted],self.matrix,self.expected).any():raise AssertionError("Candidate violates supplied affine constraints")
        if np.any(output[:,~self.matrix.any(axis=0)] != bits[:,~self.matrix.any(axis=0)]):raise AssertionError("Uncovered bits changed")
        return packed,statuses,reports


def main():
    parser=argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("corpus",type=Path)
    parser.add_argument("--matrix",type=Path,required=True)
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--information-bits",type=int,default=16)
    parser.add_argument("--order",type=int,default=2)
    parser.add_argument("--minimum-gap",type=float,default=.05)
    parser.add_argument("--maximum-flips",type=int,default=20)
    args=parser.parse_args()
    if args.out.suffix.lower() != ".npz":
        parser.error("--out must have an .npz extension")
    if args.out.resolve() in (args.corpus.resolve(),args.matrix.resolve()):
        parser.error("--out must not overwrite the source corpus or frozen matrix")
    source=np.load(args.corpus,allow_pickle=False)
    matrix=np.load(args.matrix,allow_pickle=False)
    decoder=OrderedCandidateDecoder(matrix["matrix"],matrix["expected_parity"])
    output,status,reports=decoder.decode(source["payloads"],source["soft_values"],args.information_bits,args.order,args.minimum_gap,args.maximum_flips)
    args.out.parent.mkdir(parents=True,exist_ok=True)
    np.savez_compressed(args.out,payloads=output,original_payloads=source["payloads"],statuses=status,symbol_indices=source["symbol_indices"])
    report={"source":str(args.corpus.resolve()),"source_sha256":sha256(args.corpus),"matrix_sha256":sha256(args.matrix),
        "output_sha256":sha256(args.out),"parameters":{"information_bits":args.information_bits,"order":args.order,"minimum_gap":args.minimum_gap,"maximum_flips":args.maximum_flips},
        "status_counts":{str(k):int(v) for k,v in Counter(map(int,status)).items()},"candidate_rows":reports,
        "protected_positions":decoder.covered.astype(int).tolist(),"transmitted_word_verified":False,
        "limits":["Frozen empirical model; candidate search is incomplete and can miscorrect.",
                  "Symbol metric is uncalibrated; a large candidate gap is not a probability of correctness.",
                  "Uncovered bits are unchanged and unverified.","Output is still a coded36-byte packet, not a raw vocoder frame or decoded speech."],
        "production_receiver_changed":False,"speech_decoder_complete":False}
    args.out.with_suffix(".json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({"packets":len(output),"status_counts":report["status_counts"],"output":str(args.out)},ensure_ascii=False))


if __name__ == "__main__":main()
