# Changelog

## [0.0.4rc1] - 2026-12-22

### Fixed
- `C3D4`, `C3D10`, `C3D15` and `C3D20` solids are no longer written inside out:
  their nodes are now reordered to the LIMIT convention, like `C3D6` and `C3D8`.
- Stresses are read through the support of the MED field (geometric type and
  profile). In models where shells and solids share one `SIEF_ELNO` field, they
  were assigned to the wrong elements without any warning. **Results converted
  from such models with an earlier version must be regenerated.**
- Displacements are no longer all discarded when some nodes have none.
- A group present on several mesh levels (e.g. solids and shells) is written as
  one elset instead of keeping only its last level.
- Points and other elements without a LIMIT equivalent are left out, with a
  warning, instead of being written with an invalid `UNKNOWN_*` type.
- Orientation and thickness are also mapped on `STRI65` and `S8R` shells.
- `--groups` accepts the MED group names as well as the LIMIT ones.

### Changed
- 2D elements that only mesh a face of a solid (loads, boundary conditions) are
  no longer exported as shells. Groups made only of such faces become node sets.
  `--keep-solid-faces` restores the previous behaviour.


## [0.0.3] - 2026-09-17

### Fixed
- Group names starting with a prefix LIMIT matches literally (`PROF_`, `SW_`)
  keep their underscore, so LIMIT files them under *Profile Sets* and
  *Solid Weld Generation Elsets* instead of *Other Nsets*/*Other Elsets*.
- A `*Section` is no longer written for every active elset. Only the elsets
  that carry a material/thickness (`solset`/`surfset` by default) become LIMIT
  *Property Sets*; construction, boundary-condition and weld-line groups stay
  plain elsets, matching the reference Abaqus model.

### Added
- `--limit-prefixes` and `--property-prefixes` to override both naming
  conventions for studies that do not follow the default ones.
- The writer now reports the elsets it left without a `*Section`, which would
  otherwise reach LIMIT with no material or thickness unnoticed.


## [0.0.2] - 2026-06-19

### Added
- CI/CD release pipeline

## [0.0.1] - 2026-06-17

### Added
- Initial public release of `med2limit`.
- Conversion of Code_Aster MED/RMED files to LIMIT_CAE `.linp` and `.lui` formats.
- Shell workflow with DKT elements (S3, S4, STRI65, S8R).
- Linear solid workflow with validated LIMIT node ordering for C3D8 and C3D6.
- Multi-step / multi-increment displacement and stress transfer.
- Embedded REPLO/CARCOQUE detection from `IMPR_CONCEPT` in the main result file.
- Optional separate orientation file (legacy workflow).
- Dynamic shell support level detection — works for shell-only and mixed
  hexa + shell models without manual configuration.
- Mixed stress mode: SUP/INF for shells and generic SIEF_ELNO for solids
  in the same conversion.
- Geometric signature matching for shell metadata mapping (no hardcoded
  element ID offsets).
- Automatic node set derivation from element groups when needed.
- Command-line interface (`med2limit ...`) and Python API
  (`from med2limit import MEDToLimitConverter`).
- Unit tests for type classification and shell signature mapping.
- Bundled example with full Code_Aster source files (`.comm`, `.export`)
  and test mesh.