# Supervisor image

The image packages the reporting graph and all four specialists. Its entrypoint is the report-supervisor command. CI runs its help command without credentials and checks dependency imports before publishing the tested image by digest on main. The README documents the ACA Job environment and commands.
