//! Apply the fork's UK house style after dictation style and before personal scripts.
use super::{DictationStyle, Processed, Source};
use crate::dictation::cleanup::applies_to_heard;
use regex::{Captures, Regex};
use std::sync::LazyLock;

pub(super) fn finish(
    mut output: Processed,
    source: Source,
    language: &str,
    heard: Option<&str>,
    style: Option<DictationStyle>,
) -> Processed {
    if source == Source::Dictation {
        // The old per-mode script is superseded for speech. Leave saved
        // settings intact, including the order of all other transformations.
        output.transformations.retain(|id| id != "uk-style");
        if style != Some(DictationStyle::Verbatim)
            && applies_to_heard(language, heard)
            && !output.text.is_empty()
        {
            output.text = apply(&output.text);
        }
    }
    output
}

const DAYS: [&str; 31] = [
    "first",
    "second",
    "third",
    "fourth",
    "fifth",
    "sixth",
    "seventh",
    "eighth",
    "ninth",
    "tenth",
    "eleventh",
    "twelfth",
    "thirteenth",
    "fourteenth",
    "fifteenth",
    "sixteenth",
    "seventeenth",
    "eighteenth",
    "nineteenth",
    "twentieth",
    "twenty first",
    "twenty second",
    "twenty third",
    "twenty fourth",
    "twenty fifth",
    "twenty sixth",
    "twenty seventh",
    "twenty eighth",
    "twenty ninth",
    "thirtieth",
    "thirty first",
];
const MONTH: &str =
    "January|February|March|April|May|June|July|August|September|October|November|December";
static DAY: LazyLock<String> = LazyLock::new(|| DAYS.join("|").replace(' ', "[- ]"));

fn ordinal(day: &str) -> String {
    let word = day.to_ascii_lowercase().replace('-', " ");
    let Some(index) = DAYS.iter().position(|d| *d == word) else {
        return day.into();
    };
    let number = index + 1;
    let suffix = match number {
        1 | 21 | 31 => "st",
        2 | 22 => "nd",
        3 | 23 => "rd",
        _ => "th",
    };
    format!("{number}{suffix}")
}

fn apply(text: &str) -> String {
    static OF_MONTH: LazyLock<Regex> =
        LazyLock::new(|| Regex::new(&format!(r"(?i)\b({}) of ({MONTH})\b", *DAY)).unwrap());
    static MONTH_FIRST: LazyLock<Regex> =
        LazyLock::new(|| Regex::new(&format!(r"\b({MONTH}) (?:the )?({})\b", *DAY)).unwrap());
    static ON_THE: LazyLock<Regex> =
        LazyLock::new(|| Regex::new(&format!(r"(?i)\b(on the) ({})([.,;!?]|$)", *DAY)).unwrap());
    static POUNDS: LazyLock<Regex> =
        LazyLock::new(|| Regex::new(r"(?i)\b([0-9]+(?:\.[0-9]{2})?) pounds?\b( of\b)?").unwrap());
    static PENCE: LazyLock<Regex> =
        LazyLock::new(|| Regex::new(r"(?i)\b([0-9]+) pence\b").unwrap());
    static SPELLING: LazyLock<Regex> =
        LazyLock::new(|| Regex::new(r"\b([Cc]ancel|[Tt]ravel)(ed|ing)\b").unwrap());
    static NAME: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(r#"["“]([A-Z][A-Za-z0-9_'’-]*(?: [A-Z][A-Za-z0-9_'’-]*){0,2})["”]"#).unwrap()
    });

    let text = OF_MONTH.replace_all(text, |c: &Captures| {
        format!("{} of {}", ordinal(&c[1]), &c[2])
    });
    let text = MONTH_FIRST.replace_all(&text, |c: &Captures| {
        format!("{} {}", &c[1], ordinal(&c[2]))
    });
    let text = ON_THE.replace_all(&text, |c: &Captures| {
        format!("{} {}{}", &c[1], ordinal(&c[2]), &c[3])
    });
    let text = POUNDS.replace_all(&text, |c: &Captures| {
        // Leave weights and amounts with an existing symbol or partial decimal alone.
        let before = &text[..c.get(0).unwrap().start()];
        if c.get(2).is_some() || before.ends_with(['£', '.', ',']) {
            c[0].to_owned()
        } else {
            format!("£{}", &c[1])
        }
    });
    let text = PENCE.replace_all(&text, "${1}p");
    let text = SPELLING.replace_all(&text, "${1}l$2");
    NAME.replace_all(&text, "$1").into_owned()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn dates_need_a_month_or_a_clause_ending() {
        for (spoken, written) in [
            ("the seventh of December", "the 7th of December"),
            ("August the eleventh, May twelfth", "August 11th, May 12th"),
            ("Thirteenth of June", "13th of June"),
            (
                "on the twenty-first! On the twenty second?",
                "on the 21st! On the 22nd?",
            ),
            (
                "March twenty third and on the thirty-first",
                "March 23rd and on the 31st",
            ),
            (
                "on the second floor, the first time",
                "on the second floor, the first time",
            ),
        ] {
            assert_eq!(apply(spoken), written);
        }
    }

    #[test]
    fn amounts_names_and_spelling_are_narrow() {
        for (spoken, written) in [
            ("18 pound, 12.50 pounds and 50 pence", "£18, £12.50 and 50p"),
            ("5 pounds of flour", "5 pounds of flour"),
            ("£10 pounds or 1.5 pounds", "£10 pounds or 1.5 pounds"),
            (
                "Canceled traveling, traveled, canceling",
                "Cancelled travelling, travelled, cancelling",
            ),
            (r#""Robin" met “Alex O’Neil”."#, "Robin met Alex O’Neil."),
            ("“This is a sentence.”", "“This is a sentence.”"),
        ] {
            assert_eq!(apply(spoken), written);
            assert_eq!(apply(written), written);
        }
    }
}

#[cfg(test)]
mod pipeline_tests {
    use super::super::{ContextSnapshot, DictationLabs, Profile, Profiles};
    use super::*;
    use crate::transcription::models::TranscriptionModelId::*;
    use std::sync::atomic::AtomicBool;

    fn run(
        context: ContextSnapshot,
        language: &str,
        source: Source,
        labs: DictationLabs,
        steps: &[&str],
    ) -> Processed {
        let profile = Profile::new("Global", "")
            .transformations(steps.iter().map(|s| s.to_string()).collect());
        Profiles::new(profile).process_cancellable_inner(
            "It cost 18 pounds.",
            language,
            &context,
            &AtomicBool::new(false),
            source,
            None,
            true,
            labs,
        )
    }

    #[test]
    fn fresh_modes_get_uk_style_across_models_even_without_cleanup() {
        for model in [
            CohereTranscribe2NanoMetal,
            CohereTranscribe2Nano,
            ParakeetUnifiedEnglish,
        ] {
            let context = ContextSnapshot {
                transcription_model: Some(model),
                ..Default::default()
            };
            let out = run(
                context,
                "en-US",
                Source::Dictation,
                DictationLabs::default(),
                &[],
            );
            assert_eq!(out.text, "It cost £18.");
            assert!(out.transformations.is_empty());
        }
    }

    #[test]
    fn detected_english_replaces_the_old_script_without_touching_other_steps() {
        let context = ContextSnapshot {
            heard_language: Some("en-GB".into()),
            ..Default::default()
        };
        let mut out = run(
            context,
            "auto",
            Source::Dictation,
            DictationLabs::default(),
            &["lowercase", "uk-style", "no-trailing-punctuation"],
        );
        assert_eq!(
            out.transformations,
            ["lowercase", "no-trailing-punctuation"]
        );
        out.apply_transformations(
            &Default::default(),
            &Default::default(),
            &AtomicBool::new(false),
            Source::Dictation,
        );
        assert_eq!(out.text, "it cost £18");
        assert!(out.observation.unwrap().fallback.is_none());
    }

    #[test]
    fn respects_language_typed_text_and_verbatim() {
        for (language, heard, source, style) in [
            ("auto", None, Source::Dictation, None),
            ("auto", Some("fr"), Source::Dictation, None),
            ("fr", Some("en"), Source::Dictation, None),
            ("en", None, Source::TypedText, None),
            (
                "en",
                None,
                Source::Dictation,
                Some(DictationStyle::Verbatim),
            ),
        ] {
            let context = ContextSnapshot {
                heard_language: heard.map(str::to_owned),
                ..Default::default()
            };
            let labs = DictationLabs {
                dictation_style: style,
                ..Default::default()
            };
            let out = run(context, language, source, labs, &[]);
            assert_eq!(out.text, "It cost 18 pounds.");
        }
    }
}
