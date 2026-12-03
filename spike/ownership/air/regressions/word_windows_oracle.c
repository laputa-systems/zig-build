#include <stdint.h>
#include <stddef.h>
#include <stdio.h>
extern uint16_t windowSum(size_t, uint16_t);
int main(void) {
    const size_t offsets[] = {0, 1, 8, 16, 24};
    const uint16_t fills[] = {0, 1, 2, 65535};
    for (size_t i = 0; i < sizeof offsets / sizeof offsets[0]; ++i) {
        for (size_t j = 0; j < sizeof fills / sizeof fills[0]; ++j) {
            uint16_t expected = 0;
            for (size_t word = offsets[i]; word < offsets[i] + 8; ++word) {
                if (word == 0) expected += 5;
                else if (word == 1) expected += 1;
                else if (word == 16) expected += 9;
                else expected += fills[j];
            }
            uint16_t actual = windowSum(offsets[i], fills[j]);
            if (actual != expected) {
                fprintf(stderr, "%zu %u: %u != %u\n", offsets[i], fills[j], actual, expected);
                return 1;
            }
        }
    }
    puts("20 window sums match");
    return 0;
}
