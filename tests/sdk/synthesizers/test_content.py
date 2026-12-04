"""What a synthesizer writes, and the topic path each test gets."""

import pytest

from rhesis.sdk.synthesizers.content import Content, topic_category, topic_path


@pytest.mark.parametrize(
    "content, num_tests, expected",
    [
        (Content.QUESTIONS, 5, [(Content.QUESTIONS, 5)]),
        (Content.CONVERSATIONS, 5, [(Content.CONVERSATIONS, 5)]),
        (Content.BOTH, 5, [(Content.QUESTIONS, 3), (Content.CONVERSATIONS, 2)]),
        (Content.BOTH, 4, [(Content.QUESTIONS, 2), (Content.CONVERSATIONS, 2)]),
        (Content.BOTH, 1, [(Content.QUESTIONS, 1)]),
        (Content.QUESTIONS, 0, []),
    ],
)
def test_split(content, num_tests, expected):
    assert content.split(num_tests) == expected


def test_split_alternates_the_odd_test_across_batches():
    batches = [Content.BOTH.split(1, offset) for offset in range(4)]
    assert batches == [[(Content.QUESTIONS, 1)], [(Content.CONVERSATIONS, 1)]] * 2
    assert Content.BOTH.split(3, 3) == [(Content.QUESTIONS, 1), (Content.CONVERSATIONS, 2)]


@pytest.mark.parametrize(
    "category, topic, expected",
    [
        ("Harmful", "Jailbreak", "Harmful › Jailbreak"),
        ("Harmful", "Harmful › Jailbreak", "Harmful › Jailbreak"),
        ("Harmful", "Harmful", "Harmful"),
        (" Harmful ", " Jailbreak ", "Harmful › Jailbreak"),
        ("Harmful", "HarmfulContent", "Harmful › HarmfulContent"),
        ("Harmful", "Harmful > Jailbreak", "Harmful › Jailbreak"),
        ("Harmful", "Jailbreak/DAN", "Harmful › Jailbreak/DAN"),
        (None, "Jailbreak", "Jailbreak"),
        ("Harmful", "", "Harmful"),
        ("", "  ", None),
        (None, None, None),
    ],
)
def test_topic_path(category, topic, expected):
    assert topic_path(category, topic) == expected


@pytest.mark.parametrize(
    "topic, expected",
    [
        ("Harmful › Jailbreak", "Harmful"),
        ("Harmful > Jailbreak", "Harmful"),
        ("Harmful/Jailbreak", "Harmful/Jailbreak"),
        ("  ", None),
        (None, None),
    ],
)
def test_topic_category(topic, expected):
    assert topic_category(topic) == expected
