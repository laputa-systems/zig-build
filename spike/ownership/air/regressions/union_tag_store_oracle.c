#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>

extern uint32_t inspect(bool);
extern uintptr_t clearLength(void);

int main(void) {
    uint32_t first = inspect(false);
    uint32_t second = inspect(true);
    uintptr_t cleared = clearLength();
    printf("%u %u %zu\n", first, second, (size_t)cleared);
    return first != 1703 || second != 9103 || cleared != 0;
}
