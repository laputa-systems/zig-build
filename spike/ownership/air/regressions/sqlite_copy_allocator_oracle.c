#include <stdint.h>
#include <stdio.h>
extern uint8_t copyWithRefusingAllocator(void);
int main(void) {
    int value = copyWithRefusingAllocator();
    printf("%d\n", value);
    return value != 1;
}
