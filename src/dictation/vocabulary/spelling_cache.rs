//! Keep one ordered set of compiled spelling rules with the loaded engine.
//! Rebuilding the same regular expressions for every draft and final decode
//! can cost more than the decoder on a short dictation.

use std::sync::atomic::Ordering;

use super::{
    BOOST, SCREEN_TERMS, SoundsLikeCorrections, VocabularyBoost, VocabularyEntry, correct_hex,
    correct_spellings_only, corrections_for, corrects_spellings_only, dictating,
    transcription_entries,
};
use crate::transcription::transcript::Transcript;

#[derive(Default)]
pub(crate) struct SpellingCache {
    entries: Vec<VocabularyEntry>,
    corrections: Option<Box<SoundsLikeCorrections>>,
}

impl SpellingCache {
    pub(crate) fn correct(&mut self, transcript: &mut Transcript) {
        if !corrects_spellings_only()
            || VocabularyBoost::from_index(BOOST.load(Ordering::Relaxed)) == VocabularyBoost::Off
        {
            *self = Self::default();
            return;
        }
        // Screen terms belong to this capture alone, even as protection rules.
        if dictating() && SCREEN_TERMS.with(|terms| !terms.borrow().is_empty()) {
            return correct_spellings_only(transcript);
        }
        if let Some(rules) = self.rules(transcription_entries()) {
            correct_hex(transcript, rules);
        }
    }

    fn rules(&mut self, entries: Vec<VocabularyEntry>) -> Option<&SoundsLikeCorrections> {
        // Include mode vocabulary, order, casing and terms with no aliases.
        // Even an unaliased term can protect a phrase another rule would match.
        if self.entries != entries {
            self.corrections = corrections_for(&entries).map(Box::new);
            self.entries = entries;
        }
        self.corrections.as_deref()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn entry(term: &str, spellings: &[&str]) -> VocabularyEntry {
        VocabularyEntry {
            term: term.into(),
            sounds_like: spellings.iter().map(|s| s.to_string()).collect(),
        }
    }

    #[test]
    fn a_repeated_vocabulary_reuses_rules_and_edits_take_effect_on_the_next_run() {
        let mut cache = SpellingCache::default();
        let terms = vec![entry("Rust", &["rost"])];
        let rules = cache.rules(terms.clone()).unwrap();
        assert_eq!(rules.phrases.replace("use rost"), "use Rust");
        let saved = cache.entries.as_ptr();
        assert!(cache.rules(terms).is_some());
        assert_eq!(cache.entries.as_ptr(), saved);

        let rules = cache.rules(vec![entry("Rust", &["rest"])]).unwrap();
        assert_eq!(rules.phrases.replace("rost and rest"), "rost and Rust");
        assert!(cache.rules(Vec::new()).is_none());
    }

    #[test]
    fn adding_a_protected_term_invalidates_the_matchers() {
        let mut cache = SpellingCache::default();
        let mut entries = vec![entry("Nest", &["next"])];
        let rules = cache.rules(entries.clone()).unwrap();
        assert_eq!(rules.phrases.replace("next.js"), "Nest.js");
        entries.push(entry("Next.js", &[]));
        let rules = cache.rules(entries).unwrap();
        assert_eq!(rules.phrases.replace("next.js"), "next.js");
    }
}
