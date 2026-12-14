import time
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

tokenizer, translator = load_model()


def prepare():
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

    return source_tokens, target_tokens


source_tokens, target_tokens = prepare()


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

    zh = translate_one(target_tokens[0])
    vi = translate_one(target_tokens[1])

    return time.perf_counter() - start, zh, vi


def batch():
    start = time.perf_counter()

    results = translator.translate_batch(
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

    elapsed = time.perf_counter() - start

    zh = _decode_result(
        tokenizer,
        results[0],
        target_tokens[0],
    )

    vi = _decode_result(
        tokenizer,
        results[1],
        target_tokens[1],
    )

    return elapsed, zh, vi


def parallel():
    start = time.perf_counter()

    with ThreadPoolExecutor(max_workers=2) as executor:
        f_zh = executor.submit(
            translate_one,
            target_tokens[0],
        )
        f_vi = executor.submit(
            translate_one,
            target_tokens[1],
        )

        zh = f_zh.result()
        vi = f_vi.result()

    return time.perf_counter() - start, zh, vi


print("\n===== WARM-UP =====")
batch()

for name, func in [
    ("Sequential", sequential),
    ("Batch", batch),
    ("Parallel", parallel),
]:
    print(f"\n===== {name} =====")

    for i in range(5):
        elapsed, zh, vi = func()

        print(
            f"{i+1}회: {elapsed:.3f} sec"
        )

    print("ZH:", zh)
    print("VI:", vi)
