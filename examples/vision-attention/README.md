# Example: vision / visual-attention study profile

`ro init <path> --profile vision-attention` copies `src/researchorchestra/resources/profiles/vision-attention.yaml`
into `profile_settings` of the study's `researchorchestra.yaml`. The files here show how to fill it in
and what a gaze-study experiment definition looks like. Every path, metric and number below is a
placeholder to edit: nothing here refers to a real dataset, benchmark, device or result.

- `researchorchestra.profile-excerpt.yaml` — editable `profile_settings`, budget and venue excerpt.
- `definition.scanpath-example.yaml` — a definition skeleton with subject-grouped splits and declared
  units of analysis (validate with `ro experiment add` once the referenced files exist).

Rules the profile encodes (see the study's `.researchorchestra/reference/scientific-policy.md`):
- identities (subject, scene, image, sequence, task condition) are recorded in dataset manifests
  (`identity_fields`) and listed in `split_policy.grouping_keys` so they never cross splits;
- coordinate system and fixation-duration units are stated explicitly;
- established scanpath/saliency metrics come from a cited reference implementation; approximations get
  their own metric names;
- fixations/windows are not independent observations; aggregate to subjects or model the grouping.
