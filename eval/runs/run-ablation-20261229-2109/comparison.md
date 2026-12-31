# Comparison, run-ablation-20261229-2109

850 answers over 17 configurations, scored against `answer-key.json`.

Retrieval columns cover the answerable questions only. `wrong answer` is a question that should have been refused and was not, `wrong refusal` the reverse. Sorted by nDCG.

| config               | n   | precision | recall | recall@5 | F1    | MRR   | nDCG  | nDCG@10 | wrong answer | wrong refusal | s    | tokens | USD    | vs base |
| -------------------- | --- | --------- | ------ | -------- | ----- | ----- | ----- | ------- | ------------ | ------------- | ---- | ------ | ------ | ------- |
| no_normalize         | 34  | 0.406     | 0.721  | 0.534    | 0.456 | 0.839 | 0.818 | 0.868   | 2            | 1             | 5.7  | 311k   | 0.0512 | 1.0x    |
| prompt_strict        | 34  | 0.412     | 0.744  | 0.533    | 0.465 | 0.868 | 0.814 | 0.859   | 1            | 0             | 5.6  | 308k   | 0.0497 | 1.0x    |
| temp_03              | 34  | 0.409     | 0.734  | 0.533    | 0.460 | 0.868 | 0.813 | 0.858   | 1            | 3             | 6.3  | 299k   | 0.0492 | 1.0x    |
| model_haiku          | 34  | 0.409     | 0.734  | 0.533    | 0.460 | 0.868 | 0.812 | 0.857   | 0            | 0             | 6.3  | 508k   | 0.0647 | 1.3x    |
| model_sonnet         | 34  | 0.406     | 0.733  | 0.533    | 0.458 | 0.868 | 0.811 | 0.856   | 1            | 0             | 7.7  | 517k   | 1.3007 | 25.7x   |
| prompt_cot           | 34  | 0.406     | 0.740  | 0.533    | 0.460 | 0.868 | 0.810 | 0.856   | 0            | 0             | 6.6  | 313k   | 0.0528 | 1.0x    |
| temp_06              | 34  | 0.406     | 0.733  | 0.533    | 0.458 | 0.868 | 0.810 | 0.856   | 1            | 1             | 5.9  | 310k   | 0.0509 | 1.0x    |
| model_4o             | 34  | 0.406     | 0.731  | 0.533    | 0.457 | 0.868 | 0.810 | 0.855   | 0            | 2             | 5.0  | 298k   | 0.7908 | 15.6x   |
| baseline             | 34  | 0.403     | 0.721  | 0.533    | 0.453 | 0.878 | 0.809 | 0.854   | 0            | 0             | 6.5  | 308k   | 0.0506 | 1.0x    |
| temp_09              | 34  | 0.403     | 0.721  | 0.533    | 0.453 | 0.864 | 0.806 | 0.854   | 0            | 0             | 5.9  | 307k   | 0.0505 | 1.0x    |
| prompt_few_shot      | 34  | 0.406     | 0.725  | 0.533    | 0.456 | 0.864 | 0.806 | 0.851   | 0            | 0             | 5.7  | 312k   | 0.0506 | 1.0x    |
| agentic_hybrid       | 34  | 0.319     | 0.812  | 0.545    | 0.398 | 0.795 | 0.772 | 0.818   | 1            | 0             | 10.6 | 1190k  | 0.1845 | 3.6x    |
| rank_hybrid_norerank | 34  | 0.341     | 0.649  | 0.534    | 0.391 | 0.874 | 0.753 | 0.802   | 1            | 1             | 5.7  | 275k   | 0.0456 | 0.9x    |
| rank_dense           | 34  | 0.359     | 0.677  | 0.498    | 0.413 | 0.824 | 0.752 | 0.814   | 1            | 1             | 6.4  | 271k   | 0.0450 | 0.9x    |
| agentic_keyword      | 34  | 0.275     | 0.751  | 0.517    | 0.358 | 0.767 | 0.713 | 0.753   | 1            | 2             | 9.7  | 1166k  | 0.1808 | 3.6x    |
| rank_keyword         | 34  | 0.276     | 0.536  | 0.392    | 0.318 | 0.645 | 0.600 | 0.662   | 0            | 4             | 5.1  | 272k   | 0.0445 | 0.9x    |
| rank_none            | 34  | 0.000     | 0.000  | 0.000    | 0.000 | 0.000 | 0.000 | 0.000   | 0            | 34            | 1.9  | 0k     | 0.0000 | 0.0x    |

## Against `baseline`

Difference per configuration, with a 100000 sample paired bootstrap over the 34 answerable questions, seed 20261229. Paired means the two scores for one question are subtracted before resampling, so the question's own difficulty drops out.

Three metrics are reported because different claims rest on different ones: the agentic mode is argued for on recall and penalised on nDCG. A configuration can move one and not the other. `nDCG@10` is the same ranking under the convention BEIR and `trec_eval` report, linear gain at a cutoff of 10, and it does not always agree with the column on the left about whether a difference is separable.

`sep` is no when the interval contains zero: the difference is then consistent with no difference at all, and this sample does not establish which configuration is better. It is not a claim that they are equal.

| config               | nDCG   | 95% CI           | sep | recall | 95% CI           | sep | nDCG@10 | 95% CI           | sep |
| -------------------- | ------ | ---------------- | --- | ------ | ---------------- | --- | ------- | ---------------- | --- |
| no_normalize         | +0.009 | [-0.019, +0.037] | no  | -0.001 | [-0.028, +0.022] | no  | +0.014  | [-0.007, +0.038] | no  |
| prompt_strict        | +0.005 | [-0.008, +0.021] | no  | +0.023 | [+0.000, +0.065] | no  | +0.005  | [-0.001, +0.014] | no  |
| temp_03              | +0.004 | [-0.010, +0.020] | no  | +0.013 | [-0.026, +0.062] | no  | +0.004  | [-0.003, +0.014] | no  |
| model_haiku          | +0.003 | [-0.011, +0.019] | no  | +0.013 | [-0.026, +0.062] | no  | +0.003  | [-0.005, +0.013] | no  |
| model_sonnet         | +0.002 | [-0.012, +0.018] | no  | +0.012 | [-0.026, +0.061] | no  | +0.002  | [-0.005, +0.012] | no  |
| prompt_cot           | +0.001 | [-0.012, +0.017] | no  | +0.018 | [-0.004, +0.059] | no  | +0.002  | [-0.004, +0.010] | no  |
| temp_06              | +0.001 | [-0.014, +0.018] | no  | +0.011 | [-0.026, +0.060] | no  | +0.002  | [-0.006, +0.011] | no  |
| model_4o             | +0.001 | [-0.013, +0.017] | no  | +0.010 | [-0.029, +0.059] | no  | +0.001  | [-0.004, +0.009] | no  |
| temp_09              | -0.003 | [-0.013, +0.002] | no  | +0.000 | [+0.000, +0.000] | no  | -0.000  | [-0.003, +0.003] | no  |
| prompt_few_shot      | -0.004 | [-0.015, +0.006] | no  | +0.003 | [+0.000, +0.010] | no  | -0.003  | [-0.012, +0.005] | no  |
| agentic_hybrid       | -0.037 | [-0.081, +0.005] | no  | +0.090 | [+0.026, +0.162] | yes | -0.036  | [-0.069, -0.005] | yes |
| rank_hybrid_norerank | -0.057 | [-0.105, -0.006] | yes | -0.072 | [-0.153, +0.011] | no  | -0.052  | [-0.094, -0.011] | yes |
| rank_dense           | -0.057 | [-0.111, +0.001] | no  | -0.044 | [-0.140, +0.058] | no  | -0.040  | [-0.078, +0.002] | no  |
| agentic_keyword      | -0.096 | [-0.179, -0.026] | yes | +0.030 | [-0.056, +0.112] | no  | -0.101  | [-0.184, -0.032] | yes |
| rank_keyword         | -0.209 | [-0.310, -0.118] | yes | -0.185 | [-0.284, -0.096] | yes | -0.192  | [-0.292, -0.102] | yes |
| rank_none            | -0.809 | [-0.863, -0.750] | yes | -0.721 | [-0.808, -0.630] | yes | -0.854  | [-0.892, -0.811] | yes |

## By question type

Recall, so a low column is a kind of question the corpus or the retrieval does not serve.

| config               | across_docs | exact_term | factual | german |
| -------------------- | ----------- | ---------- | ------- | ------ |
| agentic_hybrid       | 0.571       | 0.897      | 0.951   | 0.826  |
| agentic_keyword      | 0.540       | 0.919      | 0.951   | 0.625  |
| baseline             | 0.434       | 0.818      | 0.888   | 0.741  |
| model_4o             | 0.517       | 0.776      | 0.888   | 0.741  |
| model_haiku          | 0.517       | 0.776      | 0.888   | 0.752  |
| model_sonnet         | 0.511       | 0.776      | 0.888   | 0.752  |
| no_normalize         | 0.409       | 0.809      | 0.888   | 0.764  |
| prompt_cot           | 0.511       | 0.818      | 0.888   | 0.741  |
| prompt_few_shot      | 0.434       | 0.818      | 0.888   | 0.752  |
| prompt_strict        | 0.517       | 0.818      | 0.888   | 0.752  |
| rank_dense           | 0.492       | 0.659      | 0.847   | 0.703  |
| rank_hybrid_norerank | 0.442       | 0.701      | 0.868   | 0.598  |
| rank_keyword         | 0.314       | 0.722      | 0.847   | 0.315  |
| rank_none            | 0.000       | 0.000      | 0.000   | 0.000  |
| temp_03              | 0.517       | 0.776      | 0.888   | 0.752  |
| temp_06              | 0.517       | 0.776      | 0.888   | 0.746  |
| temp_09              | 0.434       | 0.818      | 0.888   | 0.741  |
