# SPDX-License-Identifier: MIT
"""A refusal the user may read, written here and never built from a cell of the file (as /check's KitError)."""


class KitError(Exception):
    def __init__(self, text: str):
        super().__init__(text)
        self.text = text
