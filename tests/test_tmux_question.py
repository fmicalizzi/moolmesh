"""Question-for-the-user detection at the end of an agent's message."""
from hub.tmux.question import STRONG, WEAK, QuestionRules, classify


def test_question_with_numbered_options_is_strong():
    text = ("Terminé el análisis de widget-services.\n\n"
            "¿Cómo seguimos?\n"
            "1. Aplico el parche ahora\n"
            "2. Espero tu revisión\n")
    assert classify(text) == STRONG


def test_authorization_question_is_strong():
    text = ("Revisé el plan.\n\n"
            "¿Autorizo al orquestador a escribir él mismo el código de acme?")
    assert classify(text) == STRONG


def test_english_question_is_strong():
    assert classify("Tests pass.\n\nShould I open the pull request now?") == STRONG
    assert classify("Done.\n\nDo you want me to deploy globex?") == STRONG


def test_rhetorical_question_mid_text_is_not_a_question():
    text = ("¿Por qué fallaba? Porque el índice estaba mal.\n\n"
            "Lo corregí y los 42 tests pasan.")
    assert classify(text) is None


def test_plain_trailing_question_mark_is_weak():
    assert classify("Listo el refactor.\n\n¿Te parece bien así?") == WEAK


def test_statement_and_empty_are_not_questions():
    assert classify("Listo, 42/42 tests verdes.") is None
    assert classify("") is None


def test_custom_rules_extend_the_phrases():
    rules = QuestionRules.from_patterns(asks=[r"\bpodés confirmar\b"])
    assert classify("Hice el cambio. Podés confirmar el despliegue", rules) == STRONG


def test_registry_rules_come_from_the_default_toml():
    from hub.tmux.question import registry_rules
    rules = registry_rules()
    assert rules.asks and rules.options is not None
    assert classify("Listo.\n\n¿Querés que lo publique?", rules) == STRONG
