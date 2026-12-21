# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Conditional means and replaceable additive categorical/context regressors."""
from dataclasses import dataclass

import numpy as np


def _finite_targets(targets, count):
    values = np.asarray(targets, float)
    if values.ndim == 1:
        values = values[:, None]
    if values.ndim != 2 or len(values) != count or not np.isfinite(values).all() or not count:
        raise ValueError("Expected nonempty finite target vectors")
    return values


def _codes(codes):
    values = np.asarray(codes)
    if not np.issubdtype(values.dtype, np.integer) or np.any(values < 0):
        raise ValueError("Expected nonnegative integer code indices")
    return values


@dataclass
class MeanTable:
    codes: np.ndarray
    means: np.ndarray
    standard_deviations: np.ndarray
    counts: np.ndarray
    recording_counts: np.ndarray
    units: str
    minimum_count: int = 3

    @classmethod
    def fit(cls, codes, targets, recording_ids, units, minimum_count=3):
        codes = _codes(codes)
        if codes.ndim != 1 or minimum_count < 1:
            raise ValueError("Expected scalar indices and a positive support threshold")
        values = _finite_targets(targets, len(codes))
        ids = np.asarray(recording_ids)
        if ids.shape != codes.shape:
            raise ValueError("Transmission IDs must accompany every observation")
        unique = np.unique(codes)
        batches = [values[codes == code] for code in unique]
        return cls(unique, np.asarray([v.mean(axis=0) for v in batches]),
                   np.asarray([v.std(axis=0) for v in batches]), np.asarray([len(v) for v in batches]),
                   np.asarray([len(np.unique(ids[codes == c])) for c in unique]), units, minimum_count)

    def predict(self, codes, *, interpolate_log_pitch=False):
        values = _codes(codes)
        output = np.full(values.shape + (self.means.shape[1],), np.nan)
        source = np.full(values.shape, "unseen_or_insufficient_support", dtype="U40")
        for i, code in enumerate(self.codes):
            if self.counts[i] >= self.minimum_count:
                output[values == code] = self.means[i]
                source[values == code] = "conditional_mean"
        if interpolate_log_pitch:
            if self.units != "source_f0_hz" or self.means.shape[1] != 1 or np.any(self.means <= 0):
                raise ValueError("Interpolation is only defined for ordered positive pitch codes")
            usable = self.counts >= self.minimum_count
            xs, ys = self.codes[usable], self.means[usable, 0]
            if len(xs) >= 2:
                missing = ~np.isfinite(output[..., 0]) & (values >= xs[0]) & (values <= xs[-1])
                output[..., 0][missing] = 2 ** np.interp(values[missing], xs, np.log2(ys))
                source[missing] = "experimental_log_pitch_interpolation"
        return output, source

    def to_dict(self):
        return {"kind": "conditional_mean", "codes": self.codes.tolist(), "means": self.means.tolist(),
                "standard_deviations": self.standard_deviations.tolist(), "counts": self.counts.tolist(),
                "recording_counts": self.recording_counts.tolist(), "units": self.units,
                "minimum_count": self.minimum_count, "manufacturer_codebook_recovered": False}

    @classmethod
    def from_dict(cls, data):
        return cls(np.asarray(data["codes"], int), np.asarray(data["means"], float),
                   np.asarray(data["standard_deviations"], float), np.asarray(data["counts"], int),
                   np.asarray(data["recording_counts"], int), data["units"], int(data["minimum_count"]))


class AdditiveEnvelopeModel:
    """Reference-coded one-hot tables plus optional centered packet context.

    A baseline category per stage fixes the ordinary additive-table gauge.
    Remaining rank deficiency is reported, never mistaken for an identified IC.
    """
    def fit(self, codes, targets, context=None, ridge=1., minimum_count=3):
        codes = _codes(codes)
        if codes.ndim != 2 or not codes.shape[1] or not np.isfinite(ridge) or ridge < 0 or minimum_count < 1:
            raise ValueError("Expected categorical stages, finite ridge and support bound")
        targets = _finite_targets(targets, len(codes))
        self.categories = [np.unique(codes[:, i]) for i in range(codes.shape[1])]
        self.counts = [np.asarray([(codes[:, i] == v).sum() for v in cats]) for i, cats in enumerate(self.categories)]
        self.minimum_count = minimum_count
        context = np.empty((len(codes), 0)) if context is None else np.asarray(context, float)
        if context.ndim != 2 or len(context) != len(codes) or not np.isfinite(context).all():
            raise ValueError("Invalid packet context")
        self.context_mean = context.mean(axis=0)
        design = self._design(codes, context)
        self.design_rank = int(np.linalg.matrix_rank(design))
        self.design_columns = design.shape[1]
        self.ridge = ridge
        penalty = np.sqrt(ridge) * np.eye(design.shape[1])
        penalty[0, 0] = 0
        self.coefficients = np.linalg.lstsq(np.vstack([design, penalty]),
                                          np.vstack([targets, np.zeros((len(penalty), targets.shape[1]))]), rcond=None)[0]
        return self

    def _design(self, codes, context):
        columns = [np.ones((len(codes), 1))]
        columns += [(codes[:, [i]] == cats[None, 1:]).astype(float) for i, cats in enumerate(self.categories)]
        columns.append(context - self.context_mean)
        return np.concatenate(columns, axis=1)

    def predict(self, codes, context=None):
        codes = _codes(codes)
        if codes.ndim != 2 or codes.shape[1] != len(self.categories):
            raise ValueError("Categorical stage shape differs from fitted model")
        context = np.empty((len(codes), 0)) if context is None else np.asarray(context, float)
        if context.shape != (len(codes), len(self.context_mean)) or not np.isfinite(context).all():
            raise ValueError("Context shape differs from fitted model")
        valid = np.ones(len(codes), bool)
        for i, cats in enumerate(self.categories):
            valid &= np.isin(codes[:, i], cats[self.counts[i] >= self.minimum_count])
        output = self._design(codes, context) @ self.coefficients
        output[~valid] = np.nan
        return output, valid

    def to_dict(self):
        return {"kind": "reference_coded_additive_ridge", "categories": [v.tolist() for v in self.categories],
                "counts": [v.tolist() for v in self.counts], "context_mean": self.context_mean.tolist(),
                "coefficients": self.coefficients.tolist(), "design_rank": self.design_rank,
                "design_columns": self.design_columns, "ridge": self.ridge, "minimum_count": self.minimum_count,
                "tables_uniquely_identified": self.design_rank == self.design_columns,
                "manufacturer_codebook_recovered": False}

    @classmethod
    def from_dict(cls, data):
        model = cls()
        model.categories = [np.asarray(v, int) for v in data["categories"]]
        model.counts = [np.asarray(v, int) for v in data["counts"]]
        model.context_mean = np.asarray(data["context_mean"], float)
        model.coefficients = np.asarray(data["coefficients"], float)
        for name in ("design_rank", "design_columns", "ridge", "minimum_count"):
            setattr(model, name, data[name])
        return model
