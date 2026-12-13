//! Labs › Transcribe in one go (fork): its Labs card.
//!
//! Not yet reviewed by native speakers, like their neighbouring tables.

const TITLE: &str = "Transcribe in one go";
const DRAFT: &str = "Draft during pauses";
const DRAFT_SUMMARY: &str = "Cohere Metal starts transcribing short dictations during a pause. If you keep talking, Hex discards the draft.";
const SUMMARY: &str = "Long dictations are transcribed in one go when you stop, not piece by piece at each pause. It can be more accurate, and the text arrives a little later.";

/// Columns: Polish, Chinese (Simplified), Japanese, German, Spanish, Ukrainian.
#[rustfmt::skip]
pub(super) const TRANSLATIONS: &[(&str, [&str; 6])] = &[
    (DRAFT, ["Szkic podczas przerw", "停顿时生成草稿", "話の合間に下書き", "Entwurf in Sprechpausen", "Borrador en las pausas", "Чернетка під час пауз"]),
    (DRAFT_SUMMARY, ["Cohere Metal zaczyna transkrybować krótkie dyktowania podczas przerwy. Jeśli mówisz dalej, Hex odrzuca szkic.", "听写短句时，Cohere Metal 会在你停顿时开始转写。如果你继续说话，Hex 会丢弃草稿。", "短い音声入力では、話が途切れたときに Cohere Metal が文字起こしを始めます。話し続けると、Hex は下書きを破棄します。", "Cohere Metal beginnt in einer Sprechpause mit der Transkription kurzer Diktate. Wenn du weitersprichst, verwirft Hex den Entwurf.", "Cohere Metal empieza a transcribir dictados breves durante una pausa. Si sigues hablando, Hex descarta el borrador.", "Cohere Metal починає розпізнавати короткі диктування під час паузи. Якщо ви продовжуєте говорити, Hex відкидає чернетку."]),
    (TITLE, ["Transkrybuj za jednym razem", "一次性转写", "まとめて文字起こし", "Am Stück transkribieren", "Transcribir de una vez", "Розпізнавати за один раз"]),
    (SUMMARY, ["Długie dyktowania są transkrybowane w całości po zakończeniu, a nie kawałek po kawałku przy każdej pauzie. Może to być dokładniejsze, a tekst pojawia się nieco później.", "长段听写会在你停止后一次性转写，而不是在每次停顿时逐段转写。这样可能更准确，但文字会稍晚出现。", "長い音声入力は、間ごとに少しずつではなく、話し終えたときにまとめて文字起こしされます。より正確になることがあり、テキストは少し遅れて表示されます。", "Lange Diktate werden am Ende in einem Durchgang transkribiert, nicht Stück für Stück bei jeder Pause. Das kann genauer sein, und der Text erscheint etwas später.", "Los dictados largos se transcriben de una vez al terminar, no por partes en cada pausa. Puede ser más preciso, y el texto llega un poco más tarde.", "Довгі диктування розпізнаються цілком, коли ви зупиняєтеся, а не частинами на кожній паузі. Це може бути точніше, а текст з'являється трохи пізніше."]),
];

pub(super) const FRENCH: &[(&str, &str)] = &[
    (DRAFT, "Brouillon pendant les pauses"),
    (
        DRAFT_SUMMARY,
        "Cohere Metal commence à transcrire les dictées courtes pendant une pause. Si vous continuez à parler, Hex supprime le brouillon.",
    ),
    (TITLE, "Transcrire d'un seul coup"),
    (
        SUMMARY,
        "Les longues dictées sont transcrites d'un seul coup quand vous arrêtez, et non morceau par morceau à chaque pause. Cela peut être plus précis, et le texte arrive un peu plus tard.",
    ),
];

pub(super) const PORTUGUESE: &[(&str, &str)] = &[
    (DRAFT, "Rascunho nas pausas"),
    (
        DRAFT_SUMMARY,
        "O Cohere Metal começa a transcrever ditados curtos durante uma pausa. Se você continuar falando, o Hex descarta o rascunho.",
    ),
    (TITLE, "Transcrever de uma vez"),
    (
        SUMMARY,
        "Os ditados longos são transcritos de uma só vez quando você para, e não por partes a cada pausa. Pode ser mais preciso, e o texto chega um pouco mais tarde.",
    ),
];

pub(super) const RUSSIAN: &[(&str, &str)] = &[
    (DRAFT, "Черновик во время пауз"),
    (
        DRAFT_SUMMARY,
        "Во время паузы Cohere Metal начинает расшифровывать короткие диктовки. Если вы продолжите говорить, Hex удалит черновик.",
    ),
    (TITLE, "Распознавать целиком"),
    (
        SUMMARY,
        "Длинные диктовки распознаются целиком, когда вы останавливаетесь, а не по частям на каждой паузе. Это может быть точнее, а текст появляется чуть позже.",
    ),
];

pub(super) const HUNGARIAN: &[(&str, &str)] = &[
    (DRAFT, "Piszkozat a szünetekben"),
    (
        DRAFT_SUMMARY,
        "A Cohere Metal szünetben kezdi átírni a rövid diktálásokat. Ha folytatja a beszédet, a Hex elveti a piszkozatot.",
    ),
    (TITLE, "Átírás egyben"),
    (
        SUMMARY,
        "A hosszú diktálásokat egyben írja át, amikor abbahagyja, nem darabonként minden szünetnél. Ez pontosabb lehet, a szöveg pedig kicsit később érkezik.",
    ),
];

pub(super) const TURKISH: &[(&str, &str)] = &[
    (DRAFT, "Duraklamalarda taslak oluştur"),
    (
        DRAFT_SUMMARY,
        "Cohere Metal kısa dikteleri durakladığınızda yazıya dökmeye başlar. Konuşmaya devam ederseniz Hex taslağı siler.",
    ),
    (TITLE, "Tek seferde yazıya dök"),
    (
        SUMMARY,
        "Uzun dikteler her duraklamada parça parça değil, durduğunuzda tek seferde yazıya dökülür. Bu daha doğru olabilir ve metin biraz daha geç gelir.",
    ),
];
