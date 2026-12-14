# Startup entrypoint: rebuild and verify the physical three-channel baseline.
from src.runtime_paths import require_hardware_enabled

require_hardware_enabled()

from src.audio.broadcast_mode import (
    BroadcastMode,
    configure_transmitter_names,
    save_mode,
)

print("========================================")
print("Auracast ZH / VI Setup")
print("========================================")

config = BroadcastMode()
configure_transmitter_names(config)

# The startup setup above is the physical three-channel baseline.  Persist it
# only after every command was sent so worker-side routing and transmitter
# names start in the same mode.
save_mode(config)

print("========================================")
print("Auracast setup complete")
print("BIG 0 : ZH")
print("BIG 1 : VI")
print("========================================")
