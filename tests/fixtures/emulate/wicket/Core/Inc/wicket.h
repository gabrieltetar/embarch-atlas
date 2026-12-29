#ifndef WICKET_H
#define WICKET_H
#include "device.h"
enum pad_mode { PAD_IN, PAD_OUT, PAD_ALT, PAD_ANALOG };
enum pad_pull { PULL_NONE, PULL_UP, PULL_DOWN };
enum wicket_run { RUN_INIT = 1, RUN_SLEEP, RUN_SPIN, RUN_STUCK, RUN_FAULT };
struct tick_cfg { uint32_t prescaler; uint32_t period; uint32_t pulse; };
void clock_init(void);
void pad_setup(GPIO_TypeDef *port, uint32_t n, uint32_t mode, uint32_t pull);
void timer_start(TIM_TypeDef *t, const struct tick_cfg *c);
void irq_on(IRQn_Type n, uint32_t priority);
void kernel_start(void);
#endif
