"""Read Prometheus exposition for the local operator dashboard."""

import math
from collections import defaultdict

from prometheus_client.parser import text_string_to_metric_families


def parse_metrics(body):
    samples = defaultdict(list)
    for family in text_string_to_metric_families(body):
        for sample in family.samples:
            samples[sample.name].append((sample.labels, sample.value))
    return dict(samples)


def total(samples, name, **labels):
    return sum(
        value
        for attributes, value in samples.get(name, [])
        if all(attributes.get(key) == expected for key, expected in labels.items())
    )


def histogram_quantile(samples, name, quantile=0.95):
    counts = defaultdict(float)
    for labels, value in samples.get(name + "_bucket", []):
        if "le" in labels:
            counts[float(labels["le"])] += value
    buckets = sorted(counts.items())
    if not buckets or not math.isinf(buckets[-1][0]) or buckets[-1][1] <= 0:
        return None
    rank, previous_bound, previous_count = quantile * buckets[-1][1], 0.0, 0.0
    for bound, count in buckets:
        if count >= rank:
            if math.isinf(bound):
                return previous_bound
            if count == previous_count:
                return bound
            return previous_bound + (bound - previous_bound) * (rank - previous_count) / (
                count - previous_count
            )
        previous_bound, previous_count = bound, count
    return None
