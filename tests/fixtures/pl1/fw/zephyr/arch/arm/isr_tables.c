#include <zephyr/kernel.h>
#include <zephyr/devicetree_generated.h>

struct _isr_table_entry {
	const void *arg;
	void (*isr)(const void *arg);
};

extern void adc_stm32_isr(const void *arg);
extern void button_isr(const void *arg);
extern void z_cstart(void);
extern void z_init_static_threads(void);

void z_irq_spurious(const void *unused)
{
	for (;;) {
	}
}

const struct _isr_table_entry _sw_isr_table[6] __attribute__((section(".gnu.linkonce.sw_isr_table"), used)) = {
	{(const void *)0x0, z_irq_spurious},
	{(const void *)0x0, z_irq_spurious},
	{(const void *)&__device_dts_ord_7, adc_stm32_isr},
	{(const void *)0x0, z_irq_spurious},
	{(const void *)&__device_dts_ord_17, button_isr},
	{(const void *)&__device_dts_ord_18, button_isr},
};

void z_arm_reset(void)
{
	z_cstart();
	z_init_static_threads();
}

extern char z_main_stack[];

const void *const _vector_table[2] __attribute__((section(".exc_vector_table"), used)) = {
	(const void *)0x20010000,
	(const void *)z_arm_reset,
};
