import { Button as AntButton } from 'antd';
import type { ReactNode } from 'react';
import styles from './Button.module.css';

type ButtonHTMLType = 'button' | 'submit' | 'reset';

interface IButtonProps {
  title: string;
  onClick?: () => void;
  isDisabled?: boolean;
  isLoading?: boolean;
  htmlType?: ButtonHTMLType;
  icon?: ReactNode;
  suffix?: ReactNode;
  className?: string;
  block?: boolean;
  variant?: 'primary' | 'secondary' | 'text';
  size?: 'sm' | 'md' | 'lg';
  'aria-label'?: string;
}

function Button({
  title,
  onClick,
  isDisabled = false,
  isLoading = false,
  htmlType = 'button',
  icon,
  suffix,
  className = '',
  block = false,
  variant = 'primary',
  size = 'md',
  'aria-label': ariaLabel,
}: IButtonProps) {
  return (
    <AntButton
      type={variant === 'primary' ? 'primary' : variant === 'text' ? 'text' : 'default'}
      htmlType={htmlType}
      onClick={onClick}
      disabled={isDisabled}
      loading={isLoading}
      icon={icon}
      block={block}
      aria-label={ariaLabel}
      className={`${styles.button} ${styles[variant]} ${styles[size]} ${className}`}
    >
      {title}
      {suffix}
    </AntButton>
  );
}

export default Button;
