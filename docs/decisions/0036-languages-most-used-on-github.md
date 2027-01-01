# 0036: Languages by how many people push them, and 64 more repositories

**Status:** Accepted. Continues 0017, 0034 and 0035.

## Context

Which languages the engine reads was decided by the repositories we happened to study. GitHub publishes how many people push each language
([Innovation Graph](https://github.com/github/innovationgraph), second quarter of 2026). In its first 50, these were not read:
Jupyter Notebook (11th), Makefile (12th), Batchfile (13th), CMake (17th), PLpgSQL (20th, seen as SQL only), Objective-C in `.m` files (25th), TeX (28th),
Assembly (34th), Jinja and Mako templates, Roff, HLSL, GLSL and ShaderLab (42nd to 44th), and MATLAB (47th).

## The repositories

The lists were written on 2027-01-01 before any of these was cloned. None was in an earlier git backtest.

- **Study set, languages already read**, up to 400 commits each: `pandas-dev/pandas`, `django/django`, `celery/celery`, `microsoft/playwright`, `webpack/webpack`, `prettier/prettier`, `element-plus/element-plus`, `quarkusio/quarkus`, `signalapp/Signal-Android`, `bitwarden/clients`, `envoyproxy/envoy`, `FFmpeg/FFmpeg`, `WordPress/wordpress-develop`, `etcd-io/etcd`, `moby/moby`, `meilisearch/meilisearch`, `jekyll/jekyll`, `signalapp/Signal-iOS`, `AppFlowy-IO/AppFlowy`, `acmesh-official/acme.sh`, `jquery/jquery`, `JetBrains/Exposed`.
- **Study set, new languages**, up to 300 commits each: `openai/openai-cookbook`, `anthropics/claude-cookbooks`, `fastai/fastai`, `SDWebImage/SDWebImage`, `gnachman/iTerm2`, `firebase/firebase-ios-sdk`, `spm/spm`, `sccn/eeglab`, `Psychtoolbox-3/Psychtoolbox-3`, `lowRISC/ibex`, `stnolting/neorv32`, `ghdl/ghdl`, `DanWBR/dwsim`, `pret/pokecrystal`, `patriciogonzalezvivo/lygia`, `CesiumGS/cesium`, `BrentOzarULTD/SQL-Server-First-Responder-Kit`, `mozilla/bigquery-etl`, `dbt-labs/dbt-utils`, `citusdata/citus`, `microsoft/vcpkg`, `buildroot/buildroot`, `latex3/latex3`, `PrestaShop/PrestaShop`, `Shopify/dawn`, `jongpie/NebulaLogger`, `owncloud/ocis`, `abapGit/abapGit`.
- **Check set**, not run and not read until the rules are final, up to 400 commits each: `huggingface/transformers`, `angular/angular`, `dotnet/maui`, `cli/cli`, `rust-lang/cargo`, `openssl/openssl`, `mozilla-mobile/firefox-ios`, `GoogleCloudPlatform/generative-ai`, `kstenerud/KSCrash`, `fieldtrip/fieldtrip`, `openhwgroup/cva6`, `timescale/timescaledb`, `openwrt/packages`, `MuseScore/MuseScore`.
- Labels, marks and publishing follow 0034. No repository is swapped after seeing its numbers.

## Decision

- **Every language in GitHub's first 50 that people write by hand is read**, apart from Roff, which is mostly generated manual pages. ShaderLab was not added either.
- **A notebook is read as its code cells**, under the line numbers of the file. Everything else in it is treated as a comment, which credentials are
  still looked for in. Code findings in a notebook ask, they don't block: it is a document that one person runs.
- **Where the ending is shared, the content decides** (`.m`, `.v`). When it doesn't tell, the more common language is taken.
- **No unit tests are asked for where projects don't write them next to the code**: hardware descriptions, MATLAB, Assembly, shaders, QML, Batch, VBScript, AWK.
  In MATLAB and Verilog 46 study commits were asked for tests and 3 of them went wrong: too few to
  tell, but the advice could not be followed in those projects.
- **Size is what has to be reviewed.** Of 91 study commits that only documentation or translations made very large, 1 went wrong.
- **Removing a feature with its tests is fine when the title names it.** Of 99 such commits 3 went wrong. Unrelated tests that go along are still reported.
- **Left as it was:** asking for tests in tooling (6% went wrong) and examples (11%): more often than in what passes, so the question is worth asking.

## Consequences

- Projects in the new languages get more reviews from the defect-risk estimate. In the check set 15% of those newly asked about went wrong, against 3.4% of
  what passed: better than passing them, worse than the average REVIEW (25%).
- After the check set was scored, one wrong finding in it was corrected: example conversations and Markdown in notebooks were reported as pasted chat text.
  The published check numbers are from before that. The 64 repositories are used up as unread ones.
