"""
SubVision AI — remembers what each line image said.

Reading lines is most of the text recognition time, and between two reads of a chat panel
most lines haven't changed. A result is reused only for an identical line image.
"""

import hashlib
from collections import OrderedDict


class CachedRecognizer:
    """
    Wraps RapidOCR's line recogniser. It must read one line at a time (rec_batch_num 1), so
    that a line's result doesn't depend on the lines read along with it.
    """

    def __init__(self, recognizer, size: int = 256) -> None:
        self._recognizer = recognizer
        self._size = size
        self._results: OrderedDict = OrderedDict()

    def __getattr__(self, name: str):
        return getattr(self._recognizer, name)

    def clear(self) -> None:
        self._results.clear()

    def __call__(self, images, return_word_box: bool = False):
        if return_word_box or not isinstance(images, list):
            return self._recognizer(images, return_word_box)
        keys = [(i.shape, hashlib.blake2b(i.tobytes(), digest_size=16).digest()) for i in images]
        found = {key: self._results[key] for key in keys if key in self._results}
        unseen = {key: image for key, image in zip(keys, images) if key not in found}
        elapsed = 0.0
        if unseen:
            results, elapsed = self._recognizer(list(unseen.values()), return_word_box)
            found.update(zip(unseen, results))
        for key in keys:
            self._results[key] = found[key]
            self._results.move_to_end(key)
        while len(self._results) > self._size:
            self._results.popitem(last=False)
        return [found[key] for key in keys], elapsed
