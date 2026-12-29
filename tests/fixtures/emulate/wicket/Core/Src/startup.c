#include <stdint.h>

extern uint32_t _sidata, _sdata, _edata, _sbss, _ebss, _estack;
int main(void);
void Reset_Handler(void);
void Default_Handler(void);
void TIM2_IRQHandler(void);

__attribute__((section(".isr_vector"), used)) const uintptr_t vectors[45] = {
	(uintptr_t)&_estack, (uintptr_t)Reset_Handler, [2 ... 43] = (uintptr_t)Default_Handler, [44] = (uintptr_t)TIM2_IRQHandler};

void Reset_Handler(void)
{
	uint32_t *src = &_sidata;
	for (uint32_t *dst = &_sdata; dst < &_edata;) {
		*dst++ = *src++;
	}
	for (uint32_t *dst = &_sbss; dst < &_ebss;) {
		*dst++ = 0;
	}
	*(volatile uint32_t *)0xE000ED88u |= 0xFu << 20;
	main();
	for (;;) {
	}
}

void Default_Handler(void)
{
	for (;;) {
	}
}
