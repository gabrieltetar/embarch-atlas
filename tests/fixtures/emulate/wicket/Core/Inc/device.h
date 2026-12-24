#ifndef DEVICE_H
#define DEVICE_H
#include <stdint.h>
#define __IO volatile
#define __NVIC_PRIO_BITS 4
typedef enum { TIM2_IRQn = 28 } IRQn_Type;
typedef struct {
  __IO uint32_t MODER;
  __IO uint32_t OTYPER;
  __IO uint32_t OSPEEDR;
  __IO uint32_t PUPDR;
  __IO uint32_t IDR;
  __IO uint32_t ODR;
  __IO uint32_t BSRR;
  __IO uint32_t LCKR;
  __IO uint32_t AFR[2];
} GPIO_TypeDef;
typedef struct {
  __IO uint32_t CR;
  uint32_t RESERVED0[18];
  __IO uint32_t AHB2ENR;
  uint32_t RESERVED1[2];
  __IO uint32_t APB1ENR1;
} RCC_TypeDef;
typedef struct {
  __IO uint32_t CR1;
  __IO uint32_t CR2;
  __IO uint32_t SMCR;
  __IO uint32_t DIER;
  __IO uint32_t SR;
  __IO uint32_t EGR;
  __IO uint32_t CCMR1;
  __IO uint32_t CCMR2;
  __IO uint32_t CCER;
  __IO uint32_t CNT;
  __IO uint32_t PSC;
  __IO uint32_t ARR;
  __IO uint32_t RCR;
  __IO uint32_t CCR1;
  __IO uint32_t CCR2;
  __IO uint32_t CCR3;
} TIM_TypeDef;
typedef struct {
  __IO uint32_t ISER[8];
  uint32_t RESERVED0[24];
  __IO uint32_t ICER[8];
  uint32_t RESERVED1[24];
  __IO uint32_t ISPR[8];
  uint32_t RESERVED2[24];
  __IO uint32_t ICPR[8];
  uint32_t RESERVED3[24];
  __IO uint32_t IABR[8];
  uint32_t RESERVED4[56];
  __IO uint8_t IP[240];
} NVIC_Type;
#define TIM2 ((TIM_TypeDef *) 0x40000000UL)
#define RCC ((RCC_TypeDef *) 0x40021000UL)
#define GPIOA ((GPIO_TypeDef *) 0x48000000UL)
#define GPIOB ((GPIO_TypeDef *) 0x48000400UL)
#define GPIOC ((GPIO_TypeDef *) 0x48000800UL)
#define NVIC ((NVIC_Type *) 0xE000E100UL)
#define RCC_CR_HSEON (1UL << 16)
#define RCC_CR_HSERDY (1UL << 17)
#define RCC_AHB2ENR_GPIOAEN (1UL << 0)
#define RCC_AHB2ENR_GPIOBEN (1UL << 1)
#define RCC_AHB2ENR_GPIOCEN (1UL << 2)
#define RCC_APB1ENR1_TIM2EN (1UL << 0)
#define TIM_CR1_CEN (1UL << 0)
#define READ_REG(REG) ((REG))
#define WRITE_REG(REG, VAL) ((REG) = (VAL))
#define MODIFY_REG(REG, CLEARMASK, SETMASK) WRITE_REG((REG), (((READ_REG(REG)) & (~(CLEARMASK))) | (SETMASK)))
#endif
