"""Fixed text, reproduced verbatim from ayoub0.docx.

Only {author} and {year} are substituted. Nothing here is ever written,
paraphrased or "improved" by a model — the copyright page is a legal
artefact, not content.
"""
from __future__ import annotations

COPYRIGHT_PARAGRAPHS: tuple[str, ...] = (
    "Copyright \u00a9 {year}",
    "All rights reserved. No part of this book may be reproduced in any form "
    "or by any electronic or mechanical means, including information storage "
    "and retrieval systems, without permission in writing from the publisher, "
    "except by a reviewer, who may quote brief passages in a review.",
    "The information contained in this book is for general information "
    "purposes only. The information is provided by {author} and while we "
    "endeavor to keep the information up to date and correct, we make no "
    "representations or warranties of any kind, express or implied, about the "
    "completeness, accuracy, reliability, suitability or availability with "
    "respect to the book or the information, products, services, or related "
    "graphics contained in the book for any purpose. Any reliance you place "
    "on such information is therefore strictly at your own risk.",
    "All trademarks and registered trademarks are the property of their "
    "respective owners and are used in this book only for identification and "
    "explanation.",
    "Permission to use copyrighted material in this book should be obtained "
    "from the copyright owner or the publisher.",
    "This book is not intended to provide medical, legal, or financial "
    "advice, and the author and publisher specifically disclaim any liability "
    "for any loss or damage caused or alleged to be caused directly or "
    "indirectly by the information in this book.",
    "{author} and the publisher of this book do not endorse or recommend any "
    "commercial products, processes, or services. The views and opinions of "
    "authors expressed in this book do not necessarily state or reflect those "
    "of the publisher of this book.",
)

# The introduction's closing paragraph.
#
# Amazon allows asking readers for a review. What it does not allow is asking
# for a *positive* one, or offering anything in return. Wording that conditions
# the ask on the reader having enjoyed the book ("if you enjoyed this...")
# solicits selectively from satisfied readers, which is the thing the policy is
# aimed at. This version asks for an honest review from everyone.
#
# Set REVIEW_NOTE = None to omit the paragraph entirely.
REVIEW_SENTENCE = None


def copyright_paragraphs(author: str, year: int) -> list[str]:
    return [p.format(author=author, year=year) for p in COPYRIGHT_PARAGRAPHS]
