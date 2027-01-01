# What stands behind each capability

This page names the tests, proofs and vector files behind each line of list 1 in
[What purnell-maneuver does](../what-it-does.md). The capability names are that page's.

A sampled test tries many inputs. A machine-checked proof (Kani) checks every input its harness
models, when it finishes.

| Capability | What stands behind it |
|---|---|
| One request, one destination | The shared vector file `testdata/vectors/canonical_target.json`, read by `canonical_target_vectors_pass`. |
| Refuses, never tidies | The `disagree_*` cases in that vector file. Six proofs: `a_scheme_is_accepted_only_as_exact_lowercase_bytes`, `the_authority_split_loses_no_byte_and_denies_user_info`, `a_port_is_accepted_only_in_its_one_canonical_spelling`, `every_accepted_port_is_written_back_the_way_it_was_read`, `an_accepted_host_name_is_already_in_its_one_spelling` and `every_byte_is_classified_the_way_the_rules_say`. |
| No two requests merge | `no_merge_one_target_means_the_same_method_scheme_host_port_and_path`, a sampled test. The Kani proof of the same name does not finish. Also the WHATWG oracle `whatwg_url_test_data_agrees_where_the_canonicalizer_accepts`, over vendored web-platform-tests data. |
| Drops the query | The `query_*` cases in the vector file, and `a_query_byte_outside_printable_ascii_is_denied_through_check`, over all 256 byte values. |
| Writes a destination back | `idempotence_a_target_written_back_canonicalizes_to_itself`, a sampled test. The Kani proof of the same name does not finish. |
| Tells MCP calls apart | The `mcp_*` cases in the vector file, `one_value_one_spelling_no_two_accepted_mcp_values_stand_for_the_same_thing`, and the proof `every_mcp_value_byte_is_classified_the_way_the_rule_says`. |
| Learns a set | Unit tests in `crates/token/src/caveat.rs`, and the flow vectors in `testdata/vectors/flow.json`. |
| Shows the set | Nothing. It is an accessor with no rule to test. Reviewing the set is a step a deployment performs, not something the library can check. |
| Signs a token | `the_same_key_and_set_always_give_the_same_token`, `the_signed_bytes_are_the_label_then_the_signed_part`, `the_signature_is_ml_dsa_65_over_the_label_and_the_signed_part`, `a_signed_token_at_the_limit_is_written_and_one_byte_over_is_refused`, `a_debug_of_a_signing_key_prints_the_id_and_no_seed_byte`, `a_sealed_token_carries_the_run_the_key_and_the_expiry`, and the flow vectors. |
| Gives the public key | `the_public_half_is_derived_from_the_seed`. |
| Checks the key list once | `an_empty_key_list_is_refused`, `more_than_four_keys_are_refused_before_any_key_is_read`, `two_keys_under_one_id_are_refused_and_one_key_under_two_ids_is_not`, `a_malformed_key_is_refused`, `a_public_key_whose_last_1920_bytes_are_one_value_is_refused`, and the three blank-key cases in `testdata/vectors/signed_tokens.json`, read by `signed_token_vectors_pass`. |
| Verifies before it reads | `the_checks_run_in_the_documented_order`, `any_edit_to_a_signed_token_denies`, `a_hand_written_canonical_token_is_denied`, `an_expired_token_is_denied`, `v1_and_v2_tokens_deny_as_unsigned`, `v3_tokens_deny_as_a_retired_version`, `the_key_id_only_picks_among_the_callers_keys_and_is_signed` and `a_malformed_signature_is_denied_before_any_signature_work`. Also the hand-written tokens and signed parts in the flow vectors, and the exact signed tokens in `testdata/vectors/signed_tokens.json`, read by `signed_token_vectors_pass` (edited, second-spelling, expired and wrong-key cases). |
| Keeps the run id out of the check | `the_run_is_read_beside_the_check_and_never_inside_it`, `the_caveat_region_is_the_caveats_and_nothing_else`, `only_a_verified_current_token_gives_a_caveats_handle`, and the compiler. No test automates the compile error, because that would need a dependency the workspace bans. A comment in `crates/token/src/format.rs` records the command to run and the error to expect. |
| Reads caveats strictly | `malformed_caveat_bodies_are_denied`, `a_malformed_expiry_is_denied_after_the_signature`, and the signed parts in the flow vectors. |
| Decides one request | `an_empty_caveat_set_allows_nothing`, and `every_observed_subset_allows_exactly_what_the_oracle_says`, which checks every subset of a small set of tricky requests against a separate hand-written oracle. |
| Names every refusal | `every_variant_has_a_unique_name`, backed by a match with no catch-all, so a new case cannot be added without being named. |
| Limits what it reads | `each_field_over_its_limit_is_denied_before_any_field_is_read`, `over_long_token_is_denied_before_reading` and `the_cost_of_presenting_is_bounded_before_any_signature_work`. |
| Always answers | `random_input_never_panics_and_always_gets_a_named_answer`, a fixed-seed random-input loop. That loop does not set the two MCP values. Random MCP bytes are tested through `gate::observe` only, in `totality_and_bounded_cost_any_bytes_give_a_bounded_target_or_a_named_denial`. |
| Compares secrets | `testdata/vectors/compare_secrets.json`, read by `shared_vectors_pass`. The constant-time property has no behaviour test: swapping the constant-time comparison for `==` changes no answer. `compare_secrets_still_compares_in_constant_time` is a guard on the source text, which is weaker than a measurement. |
| The five proofs that do not finish | `totality_any_bytes_give_a_bounded_target_or_a_named_denial`, `idempotence_a_target_written_back_canonicalizes_to_itself`, `no_merge_one_target_means_the_same_method_scheme_host_port_and_path`, `every_ipv6_address_has_exactly_one_accepted_spelling` and `a_written_mcp_value_reads_back_unchanged`. |
| Builds with no standard library | The compiler enforces `unsafe_code = "forbid"`. Clippy enforces the panic lints. The three wasm builds and `cargo deny` run in the pull-request check (`Verify`). `cargo deny` also runs before each push. |
