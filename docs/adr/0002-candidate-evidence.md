# ADR 0002 — English CTC candidate baseline

Status: Accepted for the local core.

Use a local English Wav2Vec2 model to supply frame-level character scores. A monotonic search consumes the user’s original word sequence after normalization, models inter-word gaps, and can skip reference words absent from the recording. Unique consecutive phrases in the greedy acoustic output can constrain search windows. CTC emissions supply each reported boundary, and a missed or out-of-bounds span stays null. Preserve original text, word spans and line occurrences; represent partial lines as uncertain.

The available speech-trained checkpoint is enough to test the local workflow. Coverage and tail error on the initial R&B track make manual review essential. A singing-trained backend and vocal separation need comparative benchmarking before they become defaults. Treat scores as uncalibrated.

Use decoded master samples as timing origin. An optional stem adds a user-set millisecond offset and warns when stem and master durations differ. An out-of-bounds stem span is rejected. Keep candidate provenance available independently of edits. Keep CLI exports local and atomically written without clobbering existing files.
