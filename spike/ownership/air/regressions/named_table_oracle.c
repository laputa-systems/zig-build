#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>

extern uint32_t observeFixed(uint32_t);
extern uint32_t observeMutable(uint32_t, bool);

int main(void) {
    uint32_t fixed = observeFixed(5);
    uint32_t original = observeMutable(5, false);
    uint32_t replaced = observeMutable(5, true);
    printf("%u %u %u\n", fixed, original, replaced);
    return fixed != 6 || original != 5 || replaced != 6;
}
