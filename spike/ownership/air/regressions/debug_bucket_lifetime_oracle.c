#include <stdio.h>
extern unsigned char bucketLifetime(void);
int main(void) {
    unsigned result = bucketLifetime();
    printf("%u\n", result);
    return result != 3;
}
