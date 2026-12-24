#include "wicket.h"

const volatile uint32_t wicket_run = RUN_INIT;
const struct tick_cfg cadence = {47, 999, 250};
volatile uint8_t tick_seen;
volatile uint32_t beats;
volatile float gain = 1.5f;
volatile uint32_t scaled;

void clock_init(void)
{
	RCC->CR |= RCC_CR_HSEON;
	while (!(RCC->CR & RCC_CR_HSERDY)) {
	}
	RCC->AHB2ENR |= RCC_AHB2ENR_GPIOAEN | RCC_AHB2ENR_GPIOBEN | RCC_AHB2ENR_GPIOCEN;
	RCC->APB1ENR1 |= RCC_APB1ENR1_TIM2EN;
}

void pad_setup(GPIO_TypeDef *port, uint32_t n, uint32_t mode, uint32_t pull)
{
	port->MODER = (port->MODER & ~(3u << (2u * n))) | (mode << (2u * n));
	port->PUPDR = (port->PUPDR & ~(3u << (2u * n))) | (pull << (2u * n));
}

void timer_start(TIM_TypeDef *t, const struct tick_cfg *c)
{
	t->PSC = c->prescaler;
	t->ARR = c->period;
	t->CCR3 = c->pulse;
	t->CR1 |= TIM_CR1_CEN;
}

void irq_on(IRQn_Type n, uint32_t priority)
{
	NVIC->IP[n] = (uint8_t)(priority << (8u - __NVIC_PRIO_BITS));
	NVIC->ISER[n >> 5] = 1u << (n & 31u);
}

void kernel_start(void)
{
	beats = 0;
}

int main(void)
{
	clock_init();
	pad_setup(GPIOA, 0, PAD_IN, PULL_NONE);
	pad_setup(GPIOB, 3, PAD_ALT, PULL_UP);
	GPIOB->AFR[0] = (GPIOB->AFR[0] & ~(0xFu << 12)) | (7u << 12);
	MODIFY_REG(GPIOC->MODER, 3u << 28, 1u << 28);
	MODIFY_REG(GPIOC->PUPDR, 3u << 28, 1u << 28);
	GPIOC->BSRR = 1u << 14;
	pad_setup(GPIOC, 14, PAD_OUT, PULL_DOWN);
	timer_start(TIM2, &cadence);
	irq_on(TIM2_IRQn, 3);
	scaled = (uint32_t)(gain * 2.0f);
	if (wicket_run == RUN_SLEEP) {
		__asm volatile ("wfi");
	}
	if (wicket_run == RUN_SPIN) {
		while (!tick_seen) {
		}
	}
	if (wicket_run == RUN_STUCK) {
		while ((TIM2->CNT & 0xFFFFu) != 0x1234u) {
		}
	}
	if (wicket_run == RUN_FAULT) {
		((void (*)(void))0x1FFFFFF1u)();
	}
	kernel_start();
	while (1) {
		beats++;
	}
}

void TIM2_IRQHandler(void)
{
	tick_seen = 1;
}
