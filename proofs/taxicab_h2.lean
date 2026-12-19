import OMAReductions.R_Taxicab_taxicab_for_5_2_n_R1

/-- H2 is the one-line instantiation at n = 2 of the existential form. -/
theorem OMA.solution : OMA.R_Taxicab_taxicab_for_5_2_n_R1.H2 := by
  rintro ⟨x, hx⟩
  exact ⟨2, le_rfl, x, hx⟩
