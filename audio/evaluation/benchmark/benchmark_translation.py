import time
import statistics
from concurrent.futures import ThreadPoolExecutor

from src.translation.nllb_engine import (
    load_model,
    _decode_result,
    SOURCE_LANGUAGE,
    LANGUAGES,
    BEAM_SIZE,
    MAX_DECODING_LENGTH,
)

TEXT = "작업자는 중장비 위험구역에서 즉시 벗어나십시오."
RUNS = 50
WARMUP = 5

tokenizer, translator = load_model()

tokenizer.src_lang = SOURCE_LANGUAGE

encoded = tokenizer(
    TEXT,
    add_special_tokens=True,
    truncation=True,
    max_length=192,
    return_attention_mask=False,
)

source_tokens = tokenizer.convert_ids_to_tokens(
    encoded["input_ids"]
)

target_codes = [
    LANGUAGES["zh"]["nllb_code"],
    LANGUAGES["vi"]["nllb_code"],
]

target_tokens = []

for code in target_codes:
    target_id = tokenizer.convert_tokens_to_ids(code)
    target_tokens.append(
        tokenizer.convert_ids_to_tokens([target_id])[0]
    )


def translate_one(target_token):
    result = translator.translate_batch(
        [source_tokens],
        target_prefix=[[target_token]],
        beam_size=BEAM_SIZE,
        max_decoding_length=MAX_DECODING_LENGTH,
        repetition_penalty=1.05,
        return_scores=False,
    )[0]

    return _decode_result(
        tokenizer,
        result,
        target_token,
    )


def sequential():
    start = time.perf_counter()

    translate_one(target_tokens[0])
    translate_one(target_tokens[1])

    return time.perf_counter() - start


def batch():
    start = time.perf_counter()

    translator.translate_batch(
        [source_tokens, source_tokens],
        target_prefix=[
            [target_tokens[0]],
            [target_tokens[1]],
        ],
        beam_size=BEAM_SIZE,
        max_decoding_length=MAX_DECODING_LENGTH,
        repetition_penalty=1.05,
        return_scores=False,
    )

    return time.perf_counter() - start


def parallel():
    start = time.perf_counter()

    with ThreadPoolExecutor(max_workers=2) as executor:
        f1 = executor.submit(
            translate_one,
            target_tokens[0],
        )
        f2 = executor.submit(
            translate_one,
            target_tokens[1],
        )

        f1.result()
        f2.result()

    return time.perf_counter() - start


def percentile(data, p):
    data = sorted(data)

    index = (len(data) - 1) * p
    lower = int(index)
    upper = min(lower + 1, len(data) - 1)

    fraction = index - lower

    return (
        data[lower] * (1 - fraction)
        + data[upper] * fraction
    )


def benchmark(name, func):
    print(f"\n===== {name} =====")

    print(f"Warm-up {WARMUP}회")
    for _ in range(WARMUP):
        func()

    times = []

    print(f"Measurement {RUNS}회")
    for i in range(RUNS):
        elapsed = func()
        times.append(elapsed)

        print(
            f"{i+1:02d}: "
            f"{elapsed:.3f} sec"
        )

    print("\n--- RESULT ---")
    print(
        f"Mean : {statistics.mean(times):.3f} sec"
    )
    print(
        f"P50  : {percentile(times, 0.50):.3f} sec"
    )
    print(
        f"P95  : {percentile(times, 0.95):.3f} sec"
    )
    print(
        f"Min  : {min(times):.3f} sec"
    )
    print(
        f"Max  : {max(times):.3f} sec"
    )

    return times


print("========================================")
print("NLLB Translation Benchmark")
print("========================================")
print("Device :", translator.device)
print("Compute:", translator.compute_type)
print("Runs   :", RUNS)

benchmark("Sequential", sequential)
benchmark("Batch", batch)
benchmark("Parallel", parallel)
