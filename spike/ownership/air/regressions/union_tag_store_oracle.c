#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>

extern uint32_t inspect(bool);

int main(void) {
    uint32_t first = inspect(false);
    uint32_t second = inspect(true);
    printf("%u %u\n", first, second);
    return first != 1703 || second != 9103;
}
