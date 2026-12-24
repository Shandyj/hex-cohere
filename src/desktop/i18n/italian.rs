//! Italian (it) interface strings; not yet reviewed by a native speaker.
//! Terms: dictation "dettatura", shortcut "scorciatoia", Settings
//! "Impostazioni", meetings "riunioni", vocabulary "vocabolario", modes
//! "modalità", and history "cronologia". Annotate, Labs, and model names stay
//! in English. Split into parts so each stays under the source cap.

use std::collections::HashMap;
use std::sync::OnceLock;

mod part1;
mod part2;
mod part3;
mod part4;

const PARTS: &[&[(&str, &str)]] = &[
    METAL,
    part1::TRANSLATIONS,
    part2::TRANSLATIONS,
    part3::TRANSLATIONS,
    part4::TRANSLATIONS,
    super::navigation::ITALIAN,
    super::screenshot_copy_closes::ITALIAN,
    super::recording_shift_ink::ITALIAN,
];

/// The Italian strings by their English source.
pub(super) fn table() -> &'static HashMap<&'static str, &'static str> {
    static TABLE: OnceLock<HashMap<&'static str, &'static str>> = OnceLock::new();
    TABLE.get_or_init(|| entries().collect())
}

/// Every `(english, translated)` entry across the parts, preserving
/// duplicates so tests can catch them.
pub(super) fn entries() -> impl Iterator<Item = (&'static str, &'static str)> {
    PARTS.iter().flat_map(|part| part.iter()).copied()
}

const METAL: &[(&str, &str)] = &[
    (
        "Full 2.15B Cohere 2.0 in 14 languages",
        "Cohere 2.0 completo da 2,15 miliardi di parametri in 14 lingue",
    ),
    ("Draft during pauses", "Bozza durante le pause"),
    (
        "Cohere Metal starts transcribing short dictations during a pause. If you keep talking, Hex discards the draft.",
        "Cohere Metal inizia a trascrivere i dettati brevi durante una pausa. Se continui a parlare, Hex scarta la bozza.",
    ),
    ("Transcribe in one go", "Trascrivi in una sola volta"),
    (
        "Long dictations are transcribed in one go when you stop, not piece by piece at each pause. It can be more accurate, and the text arrives a little later.",
        "I dettati lunghi vengono trascritti in una sola volta quando finisci di parlare, anziché a ogni pausa. La trascrizione può essere più precisa e il testo arriva un po’ più tardi.",
    ),
];
