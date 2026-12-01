#pragma once
#include <array>
#include <cstdint>
#include <string>

namespace pce {
// Host-only bindings. SDL scancodes/buttons are retained as numeric lookup
// indices here so consumers need not include SDL headers in their public API.
struct DesktopInputSlot {
    std::array<std::uint16_t,512> keyboard{};
    std::array<std::uint16_t,32> gamepad_buttons{};
    int gamepad_index=-1;
    unsigned deadzone=16000;
};
// Opt-in host hotkeys (#148). Keyboard keys are reserved from guest bindings.
// On a gamepad, hotkeys are combinations: hold the modifier, then press the
// action's button or trigger (with trigger hysteresis). While the modifier is
// held its combination buttons never reach the guest, and the modifier's own
// guest action, if any, is delivered as a tap only when it is released
// without a combination.
enum class DesktopHotkey : std::uint8_t {none=0,fast_forward,quick_save,quick_load,screenshot};
struct DesktopHotkeys {
    static constexpr unsigned left_trigger=32,right_trigger=33;  // After the 32 button slots.
    std::array<DesktopHotkey,512> keyboard{};
    int gamepad_index=-1;
    int modifier=-1;                             // SDL gamepad button.
    std::array<DesktopHotkey,34> gamepad{};      // Buttons, then left/right trigger.
    bool any() const {
        for(const auto h:keyboard)if(h!=DesktopHotkey::none)return true;
        return gamepad_index>=0;
    }
};
struct DesktopInputProfile {
    std::array<DesktopInputSlot,5> slots{};
    DesktopHotkeys hotkeys;
};
DesktopInputProfile default_desktop_input_profile();
// A <=16 KiB ASCII JSON schema1 file. Loading performs no SDL initialization,
// device opening, filesystem mutation or guest-state changes.
DesktopInputProfile read_desktop_input_profile(const std::string& path);
} // namespace pce
