import OMAReductions.R_EulerBrick_four_dim_euler_brick_existence_R1

/-- H2 is the n = 4 instance of the all-dimensions statement. -/
theorem OMA.solution : OMA.R_EulerBrick_four_dim_euler_brick_existence_R1.H2 := by
  intro h
  exact h 4 (by norm_num)
